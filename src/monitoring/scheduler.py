"""
Clinical Intelligence Hub — Monitoring Scheduler

Orchestrates all API and Playwright monitors. Designed to be run
via launchd (macOS) on a schedule:
  - API monitors: daily
  - Playwright monitors: weekly

Stores results in SQLite, generates addendum documents for
significant findings, and provides a CLI entry point.
"""

import hashlib
import json
import logging
import subprocess
import sys
import time
import traceback
from datetime import date
from pathlib import Path
from typing import Optional

from src.models import AlertSeverity, MonitoringAlert, PatientProfile
from src.monitoring.search_terms import SearchTerms

logger = logging.getLogger("CIH-Scheduler")


class MonitoringScheduler:
    """Orchestrates all monitoring checks."""

    def __init__(self, data_dir: Path, passphrase: str):
        self.data_dir = data_dir
        self._passphrase = passphrase
        self._profile: Optional[PatientProfile] = None
        self._profile_id: Optional[str] = None
        self._search_terms = SearchTerms()

    def run_api_monitors(self) -> list[MonitoringAlert]:
        """
        Run all API-based monitors (daily).

        Returns:
            List of new alerts found.
        """
        logger.info("Starting API monitoring run...")
        all_alerts = []

        # Load patient profile
        self._load_profile()
        if not self._profile:
            logger.warning("No patient profile loaded — skipping monitoring")
            return []

        # Load API keys
        api_keys = self._load_api_keys()

        # Run each monitor with error isolation. When one can't be checked, the person reads
        # what it looks for
        monitors = [
            ("PubMed", "new research", self._run_pubmed),
            ("OpenFDA", "recalls and side effects", self._run_openfda),
            ("ClinVar", "gene variants", self._run_clinvar),
            ("RxNorm", "discontinued medicines", self._run_rxnorm),
            ("ClinicalTrials.gov", "clinical trials", self._run_clinical_trials),
            ("PharmGKB", "how genes affect medicines", self._run_pharmgkb),
        ]

        for name, _, runner in monitors:
            try:
                logger.info(f"Running {name} monitor...")
                alerts = runner(api_keys)
                all_alerts.extend(alerts)
                logger.info(f"  {name}: {len(alerts)} alerts")
            except Exception as e:
                self._search_terms.failed[name] += 1
                logger.error(
                    "  %s monitor failed (error_type=%s)",
                    name,
                    type(e).__name__,
                )
                logger.debug(traceback.format_exc())

        self._store_left_out()
        self._store_not_checked([
            f"{name} ({news})" for name, news, _ in monitors if self._search_terms.failed[name]
        ])

        # Assess relevance and store
        new_alerts = self._process_alerts(all_alerts)

        failed = +self._search_terms.failed  # without the zeros
        by_service = ", ".join(f"{name} {number}" for name, number in failed.items())
        logger.info(
            f"API monitoring complete: {len(all_alerts)} raw, "
            f"{len(new_alerts)} new relevant alerts, "
            f"{len(self._search_terms.not_searched)} entries not looked up, "
            f"{failed.total()} failed lookups" + (f" ({by_service})" if failed else "")
        )
        return new_alerts

    def run_playwright_monitors(self) -> list[MonitoringAlert]:
        """
        Run all Playwright-based monitors (weekly).

        These scrape clinical guideline websites for updates.
        Requires Playwright to be installed.
        """
        logger.info("Starting Playwright monitoring run...")
        all_alerts = []

        self._load_profile()
        if not self._profile:
            logger.warning("No patient profile loaded — skipping monitoring")
            return []

        # Playwright monitors are optional — graceful degradation
        try:
            from src.monitoring.playwright_monitors.guideline_monitor import (
                GuidelineMonitor,
            )
            monitor = GuidelineMonitor()
            alerts = monitor.check(self._profile)
            all_alerts.extend(alerts)
        except ImportError:
            logger.info("Playwright not available — skipping guideline monitors")
        except Exception as e:
            logger.error(
                "Guideline monitor failed (error_type=%s)",
                type(e).__name__,
            )

        new_alerts = self._process_alerts(all_alerts)

        logger.info(
            f"Playwright monitoring complete: {len(all_alerts)} raw, "
            f"{len(new_alerts)} new relevant alerts"
        )
        return new_alerts

    def run_all(self) -> list[MonitoringAlert]:
        """Run all monitors (API + Playwright)."""
        api_alerts = self.run_api_monitors()
        pw_alerts = self.run_playwright_monitors()
        return api_alerts + pw_alerts

    def sweep_pubmed(self, profile_data: dict,
                     days_back: int = 30,
                     gemini_api_key: str = None) -> list[dict]:
        """
        On-demand PubMed sweep using v2.0 dict-based interface.

        Called by the "Sweep Now" button in the Alerts view.
        Uses expanded queries (symptoms, med combos, genetics)
        and optional Gemini relevance scoring.

        Args:
            profile_data: Raw vault profile dict (includes symptoms)
            days_back: How far back to search (default 30 days)
            gemini_api_key: Optional Gemini key for relevance scoring

        Returns:
            List of alert dicts ready for JSON serialization.
        """
        api_keys = self._load_api_keys()

        from src.monitoring.api_monitors.pubmed_monitor import PubMedMonitor
        monitor = PubMedMonitor(
            api_key=api_keys.get("ncbi"),
            gemini_api_key=gemini_api_key,
        )

        alerts = monitor.check_from_dict(profile_data, days_back=days_back)

        # Convert MonitoringAlert objects to dicts for JSON
        results = []
        for alert in alerts:
            severity_str = (
                alert.severity.value
                if hasattr(alert.severity, "value")
                else str(alert.severity)
            )
            results.append({
                "source": alert.source,
                "title": alert.title,
                "description": alert.description,
                "relevance": alert.relevance_explanation or "",
                "severity": severity_str,
                "url": alert.url,
            })

        logger.info("PubMed sweep complete: %d results", len(results))
        return results

    # ── Individual Monitor Runners ─────────────────────

    def _run_pubmed(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.pubmed_monitor import PubMedMonitor
        monitor = PubMedMonitor(api_key=api_keys.get("ncbi"), search_terms=self._search_terms)
        return monitor.check(self._profile, days_back=7)

    def _run_openfda(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.openfda_monitor import OpenFDAMonitor
        monitor = OpenFDAMonitor(api_key=api_keys.get("openfda"), search_terms=self._search_terms)
        return monitor.check(self._profile, days_back=30)

    def _run_clinvar(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.clinvar_monitor import ClinVarMonitor
        monitor = ClinVarMonitor(api_key=api_keys.get("ncbi"), search_terms=self._search_terms)
        return monitor.check(self._profile, days_back=30)

    def _run_rxnorm(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.rxnorm_monitor import RxNormMonitor
        monitor = RxNormMonitor(search_terms=self._search_terms)
        return monitor.check(self._profile)

    def _run_clinical_trials(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.clinical_trials_monitor import (
            ClinicalTrialsMonitor,
        )
        monitor = ClinicalTrialsMonitor(search_terms=self._search_terms)
        return monitor.check(self._profile)

    def _run_pharmgkb(self, api_keys: dict) -> list[MonitoringAlert]:
        from src.monitoring.api_monitors.pharmgkb_monitor import PharmGKBMonitor
        monitor = PharmGKBMonitor(search_terms=self._search_terms)
        return monitor.check(self._profile)

    # ── Alert Processing ───────────────────────────────

    def _store_left_out(self):
        """Name the entries that were not looked up, in one alert.

        A recall for one of them goes unnoticed, so the person has to know.
        """
        # Sorted, so that the same entries always make the same text
        entries = "; ".join(sorted(self._search_terms.not_searched))
        self._store_notice(
            "entries-not-checked", "which entries were not looked up",
            title="Some entries were not checked",
            description=entries and (
                "The daily check looks up your medicines, conditions and genes online. It left "
                "these out, in case they include a name or address, or don't apply to you: "
                f"{entries}."
            ),
            relevance=(
                "The daily check can't tell you about a recall or other news for these. "
                "Your pharmacist or doctor can look them up."
            ),
        )

    def _store_not_checked(self, sources: list[str]):
        """Name the sources where a lookup failed, in one alert.

        It has the date, so that it comes back every day until they answer, also after it was
        set aside. A source that stays silent has to be repaired.
        """
        names = ", ".join(sources)
        self._store_notice(
            "sources-not-checked", "which sources could not be checked",
            title="Some sources could not be checked",
            description=names and (
                f"On {date.today():%B %-d}, the daily check could not look up everything at: "
                f"{names}."
            ),
            relevance=(
                "There may be news that isn't shown here yet. The next daily check tries again. "
                "If you see this for several days in a row, something needs fixing."
            ),
        )

    def _store_notice(self, name: str, tells: str, title: str, description: str, relevance: str):
        """Keep one alert about the check itself, or remove it when there is no description."""
        try:
            from src.database import Database
            db = Database(self.data_dir / "cih.db")
            db.replace_alert(
                alert_id=f"{self._profile_id}-{name}",
                source="Daily check",
                title=title,
                description=description.encode(errors="ignore").decode(),
                relevance=relevance,
                severity=AlertSeverity.INFO.value,
                profile_id=self._profile_id,
            )
            db.close()
        except Exception as e:
            logger.error("Failed to store %s (error_type=%s)", tells, type(e).__name__)

    def _process_alerts(self, alerts: list[MonitoringAlert]) -> list[MonitoringAlert]:
        """Assess relevance, store in DB, generate addendums. Returns the new ones."""
        if not alerts:
            return []

        from src.monitoring.alerting.relevance import RelevanceAssessor
        assessor = RelevanceAssessor()

        relevant_pairs = assessor.filter_alerts(alerts, self._profile)
        relevant_alerts = [alert for alert, _ in relevant_pairs]

        # Store in database
        new_alerts = self._store_alerts(relevant_alerts)

        # Generate addendums for critical/high severity
        addendum_dir = self.data_dir / "addendums"
        addendum_dir.mkdir(parents=True, exist_ok=True)
        assessor.generate_addendums(new_alerts, self._profile, addendum_dir)

        return new_alerts

    def _alert_id(self, alert: MonitoringAlert) -> str:
        """The same on every run for the same finding, so that it is stored once.

        It starts with the profile: what one person dismissed must not be hidden from another,
        and Database.move_alerts puts another profile in its place.
        """
        finding = alert.finding_id or [alert.title, alert.description, alert.url]
        digest = hashlib.sha256(json.dumps([alert.source, finding]).encode()).hexdigest()
        return f"{self._profile_id}-{digest}"

    def _store_alerts(self, alerts: list[MonitoringAlert]) -> list[MonitoringAlert]:
        """Store alerts in SQLite database. Returns the ones that were not there before."""
        new_alerts = []
        try:
            from src.database import Database
            db = Database(self.data_dir / "cih.db")

            # One alert for each finding. The products of one recall can differ in status:
            # storing them one after the other would bring a dismissed alert back every day
            findings = {}
            for alert in alerts:
                findings.setdefault(self._alert_id(alert), alert)

            for alert_id, alert in findings.items():
                severity_str = (
                    alert.severity.value
                    if hasattr(alert.severity, "value")
                    else str(alert.severity)
                )
                # Half an emoji, as in an entry that was cut short, can't be saved, and the
                # alerts after it would be lost too
                title, description, relevance, state = (
                    text and text.encode(errors="ignore").decode()
                    for text in (alert.title, alert.description,
                                 alert.relevance_explanation or "", alert.state)
                )
                is_new = db.save_alert(
                    alert_id=alert_id,
                    source=alert.source,
                    title=title,
                    description=description,
                    relevance=relevance,
                    severity=severity_str,
                    url=alert.url,
                    state=state,
                    profile_id=self._profile_id,
                )
                if is_new:
                    new_alerts.append(alert)

            db.close()
        except Exception as e:
            logger.error(
                "Failed to store alerts (error_type=%s)",
                type(e).__name__,
            )
            return alerts  # Which of them are new is not known. "None" could hide a recall
        return new_alerts

    # ── Profile Loading ────────────────────────────────

    def _load_profile(self):
        """Load the patient profile the app opens on unlock."""
        if self._profile:
            return

        try:
            from src.encryption import EncryptedVault
            vault = EncryptedVault(self.data_dir, self._passphrase)
            profile_id = vault.profile_to_open()
            if profile_id is None and vault.list_profiles():
                logger.warning(
                    "Several patient profiles and none chosen — skipping monitoring"
                )
                return
            # No profiles at all: a vault saved before profiles existed.
            profile_data = vault.load_profile(profile_id)
            if profile_data:
                self._profile = PatientProfile(**profile_data)
                self._profile_id = profile_id
        except Exception as e:
            logger.error(
                "Failed to load patient profile (error_type=%s)",
                type(e).__name__,
            )

    def _load_api_keys(self) -> dict:
        """Load API keys from encrypted vault."""
        try:
            from src.encryption import EncryptedVault
            vault = EncryptedVault(self.data_dir, self._passphrase)
            return vault.load_api_keys() or {}
        except Exception as e:
            logger.debug(
                "Failed to load API keys (error_type=%s)",
                type(e).__name__,
            )
            return {}


# ── CLI Entry Point ────────────────────────────────────────

# Keychain service name written by install_monitors.sh
KEYCHAIN_SERVICE = "com.medprep.vault"


def _read_keychain_passphrase() -> Optional[str]:
    """Read the vault passphrase install_monitors.sh stored in the Keychain."""
    try:
        result = subprocess.run(
            ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-w"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        # No `security` binary (non-macOS) or a hung Keychain — degrade.
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.rstrip("\n")
    return value or None


def resolve_passphrase(cli_passphrase: Optional[str]) -> Optional[str]:
    """Resolve the vault passphrase for CLI and launchd runs.

    Order: --passphrase arg → macOS Keychain → interactive prompt
    (TTY only). Returns None when no source is available so headless
    runs can exit with a clear message instead of dying in getpass.
    """
    if cli_passphrase:
        return cli_passphrase
    keychain = _read_keychain_passphrase()
    if keychain:
        logger.info("Vault passphrase resolved from macOS Keychain")
        return keychain
    if sys.stdin.isatty():
        import getpass
        return getpass.getpass("Vault passphrase: ") or None
    return None


def main():
    """CLI entry point for running monitors."""
    import argparse

    parser = argparse.ArgumentParser(
        description="Clinical Intelligence Hub — Monitoring"
    )
    parser.add_argument(
        "--mode",
        choices=["api", "playwright", "all"],
        default="api",
        help="Which monitors to run (default: api)",
    )
    parser.add_argument(
        "--data-dir",
        type=str,
        default=str(Path(__file__).parent.parent.parent / "data"),
        help="Data directory path",
    )
    parser.add_argument(
        "--passphrase",
        type=str,
        help=(
            "Vault passphrase (falls back to the macOS Keychain entry "
            "written by install_monitors.sh, then to a prompt)"
        ),
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )

    data_dir = Path(args.data_dir)

    passphrase = resolve_passphrase(args.passphrase)
    if not passphrase:
        logger.error(
            "No vault passphrase available. Run install_monitors.sh to "
            "store it in the Keychain, or pass --passphrase."
        )
        sys.exit(1)

    scheduler = MonitoringScheduler(data_dir, passphrase)

    if args.mode == "api":
        alerts = scheduler.run_api_monitors()
    elif args.mode == "playwright":
        alerts = scheduler.run_playwright_monitors()
    else:
        alerts = scheduler.run_all()

    if alerts:
        print(f"\n{'=' * 50}")
        print(f"Found {len(alerts)} relevant alerts. The Alerts page shows them in full.")
        for a in alerts:
            sev = a.severity.value if hasattr(a.severity, "value") else str(a.severity)
            # No title: it can name the person, and launchd keeps this in a file
            print(f"  [{sev}] {a.source}")
        print(f"{'=' * 50}")
    else:
        print("\nNo new relevant alerts found.")


if __name__ == "__main__":
    main()
