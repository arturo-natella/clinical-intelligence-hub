"""
Clinical Intelligence Hub — Pass 5: PubMed Literature Search

Uses NCBI E-utilities (free public API) to search PubMed for
clinical evidence supporting AI-detected findings, and to check
that a paper a model lists is a real one.

API: https://eutils.ncbi.nlm.nih.gov/entrez/eutils/
Free tier: 3 requests/second without API key, 10/sec with key.
"""

import json
import logging
import re
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from itertools import combinations
from typing import Optional

from src.models import LiteratureCitation
from src.validation._http import urlopen_in_turn

logger = logging.getLogger("CIH-PubMed")

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _words(title: str) -> list[str]:
    """The words of a title, without capitals or accents and with "beta" for "β".

    A "The" or "A" at the start is left out, as it is in some PubMed titles.
    """
    text = unicodedata.normalize("NFKD", title.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub("[α-ω]", lambda letter: unicodedata.name(letter[0]).split()[-1].lower(), text)
    words = re.findall(r"[^\W_]+", text)
    return words[1:] if words[:1] in (["the"], ["a"], ["an"]) else words


def _same_title(listed: str, record: str, or_part: bool = False) -> bool:
    """Whether two titles differ only in how they are typed.

    With `or_part`, the listed one may lack a subtitle or the name of a series.
    """
    parts = re.split(r"[:.?]\s|--", record) if or_part else [record]
    return any(
        "".join(_words(listed)) == "".join(_words(" ".join(parts[start:end])))
        for start, end in combinations(range(len(parts) + 1), 2)
    )


class PubMedClient:
    """NCBI PubMed literature search via E-utilities."""

    def __init__(self, api_key: str = None, email: str = None):
        """
        Args:
            api_key: Optional NCBI API key. NCBI takes 10 requests a second with one,
                but urlopen_in_turn() keeps to three
            email: Optional contact address for NCBI; none is sent without it
        """
        self._api_key = api_key
        self._email = email
        self.failed = 0  # searches without an answer that could be read

    def search(self, query: str, max_results: int = 10) -> list[LiteratureCitation]:
        """
        Search PubMed for articles matching a clinical query.

        Prioritizes: systematic reviews, meta-analyses, clinical trials.
        """
        try:
            # Search for article IDs
            pmids = self._esearch(query, max_results)
            if not pmids:
                return []

            # Fetch article details
            articles = self._efetch(pmids)
            return articles

        except Exception as e:
            self.failed += 1
            logger.error("PubMed search failed (error_type=%s)", type(e).__name__)
            return []

    def search_drug_evidence(self, drug_name: str,
                             condition: str = None) -> list[LiteratureCitation]:
        """Search for evidence about a drug, optionally for a specific condition."""
        query_parts = [f"{drug_name}[MeSH Terms]"]
        if condition:
            query_parts.append(f"{condition}[MeSH Terms]")

        # Prioritize high-quality evidence
        query_parts.append(
            "(systematic review[pt] OR meta-analysis[pt] OR "
            "randomized controlled trial[pt] OR clinical trial[pt])"
        )

        query = " AND ".join(query_parts)
        return self.search(query, max_results=5)

    def search_interaction(self, drug_a: str, drug_b: str) -> list[LiteratureCitation]:
        """Search for drug interaction evidence."""
        query = (
            f'("{drug_a}"[MeSH Terms] AND "{drug_b}"[MeSH Terms] '
            f'AND "drug interactions"[MeSH Terms])'
        )
        return self.search(query, max_results=5)

    def search_cross_disciplinary(self, condition: str,
                                   specialty: str) -> list[LiteratureCitation]:
        """Search for cross-disciplinary connections."""
        query = f'"{condition}" AND "{specialty}" AND (review[pt] OR meta-analysis[pt])'
        return self.search(query, max_results=5)

    def find_paper(self, title: str, year=None, doi=None) -> Optional[LiteratureCitation]:
        """PubMed's record of a paper, or None when it has none with that title.

        Looks it up by DOI, or by title and year when there is no DOI. The year and
        DOI can be as a model wrote them. Raises when PubMed does not answer.
        """
        words = _words(title)
        by_doi = re.search(r"10\.\d{4,9}/[!#-~]{1,200}", str(doi))
        by_year = re.search(r"(19|20)\d\d", str(year))
        if words and by_doi:
            query = f'"{by_doi[0].rstrip(".,;")}"[doi]'
        elif words and by_year:
            # [ti:~0] means side by side in the title; PubMed's search fails on very long
            # ones. Letters about a paper often carry its exact title.
            query = (
                f'"{" ".join(words[:40])}"[ti:~0] AND {by_year[0]}[dp] '
                "NOT (letter[pt] OR comment[pt])"
            )
        else:
            return None

        pmids = self._ask(self._esearch, query, 10)
        papers = self._ask(self._efetch, pmids) if pmids else []
        for paper in papers:
            if _same_title(title, paper.title, or_part=bool(by_doi)):
                return paper
        return None

    @staticmethod
    def _ask(request, *args):
        """Make a request, up to three times. Stays under NCBI's three a second."""
        for wait in (0.34, 1, 2):
            time.sleep(wait)
            try:
                return request(*args)
            except Exception as e:
                error = e
        raise error

    # ── E-utilities API ─────────────────────────────────────

    def _esearch(self, query: str, max_results: int) -> list[str]:
        """Search PubMed and return PMIDs."""
        params = {
            "db": "pubmed",
            "term": query,
            "retmax": str(max_results),
            "sort": "relevance",
            "retmode": "json",
        }
        if self._email:
            params["email"] = self._email
        if self._api_key:
            params["api_key"] = self._api_key

        url = f"{EUTILS_BASE}/esearch.fcgi?{urllib.parse.urlencode(params)}"

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ClinicalIntelligenceHub/1.0"},
        )
        with urlopen_in_turn(req) as response:
            data = json.loads(response.read().decode())

        return data["esearchresult"]["idlist"]

    def _efetch(self, pmids: list[str]) -> list[LiteratureCitation]:
        """Fetch article details for a list of PMIDs."""
        if not pmids:
            return []

        params = {
            "db": "pubmed",
            "id": ",".join(pmids),
            "retmode": "xml",
        }
        if self._email:
            params["email"] = self._email
        if self._api_key:
            params["api_key"] = self._api_key

        url = f"{EUTILS_BASE}/efetch.fcgi?{urllib.parse.urlencode(params)}"

        req = urllib.request.Request(
            url,
            headers={"User-Agent": "ClinicalIntelligenceHub/1.0"},
        )
        with urlopen_in_turn(req) as response:
            xml_data = response.read().decode()

        return self._parse_pubmed_xml(xml_data)

    def _parse_pubmed_xml(self, xml_data: str) -> list[LiteratureCitation]:
        """Parse PubMed XML response into LiteratureCitation models."""
        citations = []

        try:
            root = ET.fromstring(xml_data)

            for article in root.findall(".//PubmedArticle"):
                try:
                    citation = article.find(".//MedlineCitation")
                    if citation is None:
                        continue

                    pmid_elem = citation.find("PMID")
                    pmid = pmid_elem.text if pmid_elem is not None else None

                    article_elem = citation.find("Article")
                    if article_elem is None:
                        continue

                    # Title
                    title_elem = article_elem.find("ArticleTitle")
                    title = self._get_element_text(title_elem) or "Untitled"

                    # Authors
                    author_list = article_elem.find("AuthorList")
                    authors = self._parse_authors(author_list)

                    # Journal
                    journal_elem = article_elem.find("Journal/Title")
                    journal = journal_elem.text if journal_elem is not None else None

                    # Year
                    year = None
                    pub_date = article_elem.find("Journal/JournalIssue/PubDate")
                    if pub_date is not None:
                        # Some records only have a MedlineDate, such as "2005 Mar 19-25"
                        date = pub_date.findtext("Year") or pub_date.findtext("MedlineDate")
                        digits = re.search(r"\d{4}", date or "")
                        year = int(digits[0]) if digits else None

                    # DOI
                    doi = None
                    for id_elem in article_elem.findall("ELocationID"):
                        if id_elem.get("EIdType") == "doi":
                            doi = id_elem.text
                    if not doi:
                        # Many older records have it only here. The reference list
                        # further down holds the DOIs of other papers.
                        doi = article.findtext("PubmedData/ArticleIdList/ArticleId[@IdType='doi']")

                    citations.append(LiteratureCitation(
                        title=title,
                        authors=authors,
                        journal=journal,
                        year=year,
                        doi=doi,
                        pubmed_id=pmid,
                    ))

                except Exception as e:
                    logger.debug("Failed to parse article (error_type=%s)", type(e).__name__)
                    continue

            # With another root it is an error message, or someone else's page. A chapter of
            # a book isn't read here either, but that is no failure
            books = root.findall("PubmedBookArticle")
            if root.tag != "PubmedArticleSet" or len(citations) + len(books) < len(root):
                self.failed += 1

        except ET.ParseError as e:
            self.failed += 1
            logger.error("PubMed XML parse failed (error_type=%s)", type(e).__name__)

        return citations

    @staticmethod
    def _parse_authors(author_list) -> Optional[str]:
        """Parse author list into 'First Author et al.' format."""
        if author_list is None:
            return None

        authors = author_list.findall("Author")
        if not authors:
            return None

        first = authors[0]
        last_name = first.find("LastName")
        if last_name is None:
            last_name = first.find("CollectiveName")  # a study group, not a person
        initials = first.find("Initials")

        if last_name is not None:
            name = last_name.text
            if initials is not None:
                name += f" {initials.text}"
            if len(authors) > 1:
                name += " et al."
            return name

        return None

    @staticmethod
    def _get_element_text(elem) -> Optional[str]:
        """Get text content of an XML element, including nested elements."""
        if elem is None:
            return None
        # ElementTree .text may miss nested tags, use itertext
        return "".join(elem.itertext()).strip() or None
