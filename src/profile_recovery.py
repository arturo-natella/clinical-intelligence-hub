"""
Clinical Intelligence Hub — Stray Profile Copy Recovery

Some saves once skipped the open profile and wrote the whole profile to the
single-file vault of the pre-profile era (``patient_profile.enc``). Each unlock
then migrated that file into a new profile called "My Records". Those copies
hold real edits the open profile lacks, so they are folded back into it:
whatever the profile is missing is added, and nothing it holds is removed.

``fold_stray_copies`` does the vault work; the rest are pure functions over
profile dicts.
"""

import logging
from copy import deepcopy
from datetime import datetime

from src.database import Database

logger = logging.getLogger("CIH-ProfileRecovery")

# The name EncryptedVault.migrate_legacy_profile gives a migrated copy.
MIGRATED_PROFILE_NAME = "My Records"


def fold_stray_copies(vault, sample: dict) -> int:
    """Fold the stray copies in a vault into the patient's profile.

    Only when exactly one profile can own them: the one profile not named
    "My Records" or, when every profile has that name, the oldest. A copy is
    folded only when it shares a record ID with that profile, holds no
    records of the built-in ``sample`` patient, and keeps every analysed
    file's results in view. Anything else stays exactly as it is. Folded
    copies move to the vault's recovered folder. Returns how many copies
    were folded.
    """
    profiles = vault.list_profiles()
    named = [p for p in profiles if p.get("name") != MIGRATED_PROFILE_NAME]
    migrated = [p for p in profiles if p.get("name") == MIGRATED_PROFILE_NAME]
    if len(named) == 1:
        owner = named[0]
    elif not named and migrated:
        owner, migrated = migrated[0], migrated[1:]
    else:
        return 0

    try:
        profile = vault.load_profile(owner["id"]) or {}
    except Exception as e:
        logger.error(
            "Stray copies not folded: the profile could not be read (error_type=%s)",
            type(e).__name__,
        )
        return 0

    copies = [(path, None) for path in vault.single_file_copies()]
    copies += [(vault.profile_file(p["id"]), p["id"]) for p in migrated]
    folded = []
    for path, copy_id in copies:
        try:
            copy = vault.read_copy(path)
        except Exception as e:
            logger.warning(
                "Stray copy left in place: it could not be read (error_type=%s)",
                type(e).__name__,
            )
            continue
        if not (
            isinstance(copy, dict)
            and holds_same_records(profile, copy)
            and not holds_sample_records(copy, sample)
            and results_stay_visible(profile, copy)
        ):
            continue
        profile, added = fold_stray_copy(profile, copy)
        folded.append((path, copy_id, added))

    if not folded:
        return 0
    # The copy's alerts first: once it is gone, nobody would see them. If this fails, nothing
    # has changed yet, and the next unlock tries again
    db = Database(vault.data_dir / "cih.db")
    for _, copy_id, _ in folded:
        db.move_alerts(copy_id, owner["id"])
    db.close()
    vault.save_profile(profile, owner["id"])
    for path, copy_id, added in folded:
        vault.retire_copy(path, copy_id)
        logger.info(
            "Folded a stray profile copy (symptoms=%d, episodes=%d, counters=%d, "
            "readings=%d, questions=%d, location=%d)",
            added["symptoms"], added["episodes"], added["counters"],
            added["readings"], added["questions"], added["location"],
        )
    return len(folded)


def fold_stray_copy(profile: dict, stray: dict) -> tuple[dict, dict]:
    """Merge a stray copy into the profile it came from.

    Analysis results (the clinical timeline, analysis and processed files)
    come from whichever copy was analysed last, the profile on a tie. What
    the patient entered is the profile's, plus what only the copy holds:
    symptoms with their episodes and counters, tracker readings and doctor
    questions, matched by ID or question text. Demographics such as the
    location fill gaps only. Findings set aside only in the copy are shown
    again: adding them could hide a finding the patient brought back.

    Returns the merged profile and how many items of each kind the profile
    gained (counts only, so safe to log).
    """
    results = stray if _analysed_later(stray, profile) else profile
    merged = deepcopy(results)
    added = dict.fromkeys(
        ("symptoms", "episodes", "counters", "readings", "questions", "location"), 0,
    )

    symptoms = deepcopy(_timeline(profile).get("symptoms") or [])
    by_id = {s.get("symptom_id"): s for s in symptoms if isinstance(s, dict)}
    for symptom in _timeline(stray).get("symptoms") or []:
        if not isinstance(symptom, dict):
            continue
        shared = by_id.get(symptom.get("symptom_id")) if symptom.get("symptom_id") else None
        if shared is None:
            added["symptoms"] += _add_missing(symptoms, [symptom], "symptom_id")
            continue
        for field, key, kind in (
            ("episodes", "episode_id", "episodes"),
            ("counter_definitions", "counter_id", "counters"),
        ):
            added[kind] += _add_missing(
                shared.setdefault(field, []), symptom.get(field) or [], key,
            )
    merged.setdefault("clinical_timeline", {})["symptoms"] = symptoms

    readings = deepcopy(profile.get("vitals_log") or [])
    added["readings"] = _add_missing(readings, stray.get("vitals_log") or [], "id")
    merged["vitals_log"] = readings

    analysis = merged.setdefault("analysis", {})
    questions = deepcopy(_analysis(profile).get("questions_for_doctor") or [])
    asked = {_question_text(q) for q in questions}
    for question in _analysis(stray).get("questions_for_doctor") or []:
        text = _question_text(question)
        if text and text not in asked:
            questions.append(deepcopy(question))
            asked.add(text)
            added["questions"] += 1
    analysis["questions_for_doctor"] = questions
    analysis["dismissed_findings"] = deepcopy(
        _analysis(profile).get("dismissed_findings") or []
    )

    demographics = deepcopy(stray.get("demographics") or {})
    for field, value in (profile.get("demographics") or {}).items():
        if value not in (None, "") or field not in demographics:
            demographics[field] = deepcopy(value)
    if demographics.get("location") and not (profile.get("demographics") or {}).get("location"):
        added["location"] = 1
    merged["demographics"] = demographics

    return merged, added


def holds_same_records(profile: dict, stray: dict) -> bool:
    """Whether the copy demonstrably holds this profile's records.

    Only a shared record ID counts: the profile's own model ID, a symptom,
    episode, counter or tracker reading ID, or the hash of an analysed file.
    Names, questions, locations and empty profiles prove nothing; they could
    belong to someone else.
    """
    return bool(_record_ids(profile) & _record_ids(stray))


def holds_sample_records(copy: dict, sample: dict) -> bool:
    """Whether the copy contains records of the built-in sample patient."""
    sample_symptoms = {
        s.get("symptom_id") for s in _timeline(sample).get("symptoms") or []
        if isinstance(s, dict) and s.get("symptom_id")
    }
    if any(
        isinstance(s, dict) and s.get("symptom_id") in sample_symptoms
        for s in _timeline(copy).get("symptoms") or []
    ):
        return True
    for field, sample_items in _timeline(sample).items():
        if field == "symptoms" or not isinstance(sample_items, list):
            continue
        if any(item in sample_items for item in _timeline(copy).get(field) or []):
            return True
    return False


def results_stay_visible(profile: dict, stray: dict) -> bool:
    """Whether folding keeps every analysed file's results in view.

    Folding shows one copy's analysis results. That copy must have analysed
    every record file the other one did, or those results would drop out.
    """
    shown, hidden = (stray, profile) if _analysed_later(stray, profile) else (profile, stray)
    return _file_hashes(hidden) <= _file_hashes(shown)


# ── Helpers ──────────────────────────────────────────────────


def _timeline(profile: dict) -> dict:
    timeline = profile.get("clinical_timeline")
    return timeline if isinstance(timeline, dict) else {}


def _analysis(profile: dict) -> dict:
    analysis = profile.get("analysis")
    return analysis if isinstance(analysis, dict) else {}


def _analysed_later(copy: dict, profile: dict) -> bool:
    """``updated_at`` moves with every analysis checkpoint and insight save."""
    try:
        return datetime.fromisoformat(str(copy["updated_at"])) > datetime.fromisoformat(
            str(profile["updated_at"])
        )
    except (KeyError, TypeError, ValueError):
        return bool(copy.get("updated_at")) and not profile.get("updated_at")


def _add_missing(items: list, extra: list, key: str) -> int:
    """Append each dict in ``extra`` that ``items`` lacks (by ``key``)."""
    known = {item.get(key) for item in items if isinstance(item, dict) and item.get(key)}
    count = 0
    for item in extra:
        if not isinstance(item, dict):
            continue
        item_key = item.get(key)
        if item_key in known if item_key else item in items:
            continue
        items.append(deepcopy(item))
        if item_key:
            known.add(item_key)
        count += 1
    return count


def _question_text(entry) -> str:
    text = entry.get("question") if isinstance(entry, dict) else entry
    return str(text or "").strip().lower()


def _file_hashes(profile: dict) -> set:
    return {
        f.get("sha256_hash") for f in profile.get("processed_files") or []
        if isinstance(f, dict) and f.get("sha256_hash")
    }


def _record_ids(profile: dict) -> set:
    ids = {("profile", profile.get("profile_id"))}
    for symptom in _timeline(profile).get("symptoms") or []:
        if not isinstance(symptom, dict):
            continue
        ids.add(("symptom", symptom.get("symptom_id")))
        ids.update(("episode", e.get("episode_id"))
                   for e in symptom.get("episodes") or [] if isinstance(e, dict))
        ids.update(("counter", c.get("counter_id"))
                   for c in symptom.get("counter_definitions") or [] if isinstance(c, dict))
    ids.update(("reading", r.get("id"))
               for r in profile.get("vitals_log") or [] if isinstance(r, dict))
    ids.update(("file", digest) for digest in _file_hashes(profile))
    return {(kind, value) for kind, value in ids if value}
