#!/usr/bin/env python3
"""CI-discovered unit tests for scripts/tag_clips.py and scripts/tagging/."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import tag_clips  # noqa: E402
from scripts.tagging.applier import apply_approved_proposals, load_parse_submission_module  # noqa: E402
from scripts.tagging.db import (  # noqa: E402
    get_status_dashboard,
    open_workspace_db,
    sync_workspace,
    upsert_proposal,
)
from scripts.tagging.knowledge import (  # noqa: E402
    is_valid_markdown_entry,
    load_frontmatter,
    load_knowledge_store,
    persist_feedback_learning,
)
from scripts.tagging.review_ui import _record_decision_and_learn  # noqa: E402
from scripts.tagging.topics import run_proposer_for_topic  # noqa: E402
from scripts.tagging.topics.people import (  # noqa: E402
    find_fuzzy_typo_warning,
    parse_clip_title_structure,
)


def _seed_temp_repo(root: Path) -> None:
    """Create a self-contained mini Lindy Collection repository for hermetic testing."""
    (root / ".github" / "scripts").mkdir(parents=True)
    src_ps = REPO_ROOT / ".github" / "scripts" / "parse_submission.py"
    (root / ".github" / "scripts" / "parse_submission.py").write_text(
        src_ps.read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (root / "scripts" / "tagging" / "data").mkdir(parents=True)
    (root / "scripts" / "tagging" / "data" / "people_aliases.yml").write_text(
        "schema_version: 1\naliases:\n  felix berghall: felix_berghall\ndisplay_names: {}\n",
        encoding="utf-8",
    )
    (root / "scripts" / "tagging" / "data" / "partnerships.yml").write_text(
        "schema_version: 1\npartnerships: {}\nevent_rosters: {}\n",
        encoding="utf-8",
    )
    (root / "scripts" / "tagging" / "data" / "topic_rules.yml").write_text(
        "schema_version: 1\ntopics: {}\n",
        encoding="utf-8",
    )

    for col in ("_people", "_aerials", "_jazz", "_routines", "_historical_clips", "_events", "_clips"):
        (root / col).mkdir()

    (root / "_people" / "felix_berghall.md").write_text("---\nlayout: post\ntitle: Felix Berghäll\n---\n", encoding="utf-8")
    (root / "_people" / "pamela_gaizutyte.md").write_text("---\nlayout: post\ntitle: Pamela Gaizutyte\n---\n", encoding="utf-8")
    # Editor autosave noise that must be ignored
    (root / "_people" / "#sing_lim.md#").write_text("---\nlayout: post\ntitle: Ignore\n---\n", encoding="utf-8")
    (root / "_aerials" / "the-frankie.md").write_text("---\nlayout: post\ntitle: The Frankie\nclips: []\n---\n", encoding="utf-8")
    (root / "_aerials" / "kaye-flip.md").write_text("---\nlayout: post\ntitle: Kaye Flip\nclips: []\n---\n", encoding="utf-8")
    (root / "_routines" / "tranky_doo.md").write_text("---\nlayout: post\ntitle: The Tranky Doo\nclips: []\n---\n", encoding="utf-8")
    (root / "_jazz" / "suzie_q.md").write_text("---\nlayout: post\ntitle: Suzie Q\nclips: []\n---\n", encoding="utf-8")
    (root / "_events" / "ilhc_2022.md").write_text("---\nlayout: post\ntitle: ILHC 2022\nclips: []\n---\n", encoding="utf-8")

    # Seed clip 1: Full-name couple clip (seeds cross-archive partnership for Pamela & Tadas)
    (root / "_clips" / "full_name_couple.md").write_text(
        "---\nlayout: post\ntitle: ILHC 2022 - Invitational Classic - Pamela Gaizutyte & Tadas Vasiliauskas\n"
        "youtube_id: aaaaaaaaaaa\nevent: ilhc_2022\nclip_type: competition\n---\n",
        encoding="utf-8",
    )
    # Seed clip 2: First-name-only couple clip resolved via partnership graph
    (root / "_clips" / "first_name_couple.md").write_text(
        '---\nlayout: post\ntitle: "1st Place: Pamela & Tadas - Invitational Classic - ILHC 2022"\n'
        "youtube_id: bbbbbbbbbbb\nevent: ilhc_2022\nclip_type: competition\n---\n",
        encoding="utf-8",
    )
    # Seed clip 3: Ambiguous first-name couple clip waiting for feedback learning
    (root / "_clips" / "ambig_coline_tom.md").write_text(
        '---\nlayout: post\ntitle: "1st Place: Coline & Tom - Open Lindy Hop Draw Finals - ILHC 2022"\n'
        "youtube_id: ccccccccccc\nevent: ilhc_2022\nclip_type: competition\n---\n",
        encoding="utf-8",
    )
    (root / "_clips" / "ambig_coline_tom_2.md").write_text(
        "---\nlayout: post\ntitle: Coline & Tom - Open Classic - ILHC 2022\n"
        "youtube_id: ddddddddddd\nevent: ilhc_2022\nclip_type: competition\n---\n",
        encoding="utf-8",
    )
    # Seed clip 4: Team routine with '&' in team name + routine clip
    (root / "_clips" / "team_dark_stormy.md").write_text(
        "---\nlayout: post\ntitle: ILHC 2022 - Open Team - Dark & Stormy\n"
        "youtube_id: eeeeeeeeeee\nevent: ilhc_2022\nclip_type: performance\n---\n",
        encoding="utf-8",
    )
    (root / "_clips" / "solo_tranky_clip.md").write_text(
        "---\nlayout: post\ntitle: Solo Jazz Workshop - Tranky Doo & Suzie Q\n"
        "youtube_id: fffffffffff\nclip_type: routine\n---\n",
        encoding="utf-8",
    )


class TestTitleParserAndKnowledge(unittest.TestCase):
    def test_title_parser_edge_cases(self) -> None:
        self.assertFalse(is_valid_markdown_entry(Path("_people/#sing_lim.md#")))
        self.assertFalse(is_valid_markdown_entry(Path("_people/sing_lim.md~")))

        # Division ampersands never mistaken for dancer pairs
        r_solo = parse_clip_title_structure("1st: Malik Derin Kucumen - All-Star Solo Jazz & Charleston Finals - ILHC 2021")
        self.assertEqual(r_solo["bucket"], "solo_dancer")
        self.assertEqual(r_solo["raw_names"], ["Malik Derin Kucumen"])

        r_mm = parse_clip_title_structure("Camp Hollywood 2019: Advanced Mix & Match Final Spotlights")
        self.assertEqual(r_mm["bucket"], "multi_couple")

        r_team = parse_clip_title_structure("Camp Hollywood 2018 - Open Team - Dark & Stormy")
        self.assertEqual(r_team["bucket"], "team")

        # Parenthetical country dash + two-letter initials + honorific extra space
        r_country = parse_clip_title_structure(
            "ILHC 2020 - Advanced Classic Lindy Hop - Karine Hermes & Hunter Krikac (Brazil - United States)"
        )
        self.assertEqual(r_country["raw_names"], ["Karine Hermes", "Hunter Krikac"])

        r_initials = parse_clip_title_structure("ILHC 2017   Open Showcase Finals   Olivia Taylor & PJ Ryan")
        self.assertEqual(r_initials["raw_names"], ["Olivia Taylor", "PJ Ryan"])

        r_st = parse_clip_title_structure("Camp Hollywood 2017 - Open Showcase - Kevin St  Laurent & Claire Chen")
        self.assertEqual(r_st["raw_names"], ["Kevin St Laurent", "Claire Chen"])

        r_with = parse_clip_title_structure("30's Charleston Footwork Lesson (mirrored) with Frankie Manning and Erin Stevens")
        self.assertEqual(r_with["raw_names"], ["Frankie Manning", "Erin Stevens"])

        # Youth Team Showcase -> team; trailing division words without dash; comma-separated 3-dancer & event-prefix comma
        r_youth_team = parse_clip_title_structure("1st Place: Jump n' Jive - Youth Team Showcase - ILHC 2022")
        self.assertEqual(r_youth_team["bucket"], "team")

        r_no_dash = parse_clip_title_structure("3rd Place: Natalia & Jeremy Invitational Classic - ILHC 2021")
        self.assertEqual(r_no_dash["bucket"], "two_dancer")
        self.assertEqual(r_no_dash["raw_names"], ["Natalia", "Jeremy"])

        r_multi3 = parse_clip_title_structure(
            "Doin' the Jive - The Classics Vintage Dance Workshops - Joshua Welter, Kelly Porter & Mike Faltesek"
        )
        self.assertEqual(r_multi3["bucket"], "multi_dancer_named")
        self.assertEqual(r_multi3["raw_names"], ["Joshua Welter", "Kelly Porter", "Mike Faltesek"])

        r_comma_pref = parse_clip_title_structure(
            "1955 Harvest Moon Ball Jitterbug Champion, Ruth Sugar Sulivan & George Sullivan"
        )
        self.assertEqual(r_comma_pref["bucket"], "two_dancer")
        self.assertEqual(r_comma_pref["raw_names"], ["Ruth Sugar Sulivan", "George Sullivan"])

    def test_fuzzy_typo_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            ks = load_knowledge_store(root)
            warn = find_fuzzy_typo_warning("feliz_berghall", "Feliz Berghall", ks)
            self.assertIsNotNone(warn)
            assert warn is not None
            self.assertEqual(warn["close_slug"], "felix_berghall")


class TestReEntrantMultiTopicWorkflow(unittest.TestCase):
    def test_end_to_end_reentrancy_feedback_multi_topic_and_apply(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            db_path = root / ".tagging" / "workspace.sqlite3"

            # 1. Run CLI propose for 'people' and 'routines' and 'jazz' independently
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "routines", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "jazz", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )

            # 2. Verify partnership graph resolved first_name_couple ('Pamela & Tadas') and deferred team_dark_stormy
            conn = open_workspace_db(db_path)
            p_first = conn.execute(
                "SELECT tier, proposed_payload_json FROM proposals WHERE proposal_key = 'first_name_couple:people:whole'"
            ).fetchone()
            self.assertEqual(p_first["tier"], "partnership_inferred")
            self.assertEqual(
                json.loads(p_first["proposed_payload_json"])["global"]["people"],
                ["pamela_gaizutyte", "tadas_vasiliauskas"],
            )

            p_team = conn.execute(
                "SELECT scope_kind FROM proposals WHERE proposal_key = 'team_dark_stormy:people:whole'"
            ).fetchone()
            self.assertIsNone(p_team)

            # Seed a legacy pending verify_empty team proposal and verify re-running `propose` prunes it
            with conn:
                upsert_proposal(
                    conn,
                    proposal_key="team_dark_stormy:people:whole",
                    clip_id="team_dark_stormy",
                    topic="people",
                    scope_kind="verify_empty",
                    tier="high_confidence",
                    rung_used=1,
                    confidence=0.9,
                    proposed_payload={"review_status": {"people": "complete"}},
                    signals={"bucket": "team"},
                )

            # 3. Human accepts first_name_couple, and edits ambig_coline_tom -> live-upgrades ambig_coline_tom_2!
            _record_decision_and_learn(
                conn,
                repo_root=root,
                proposal_key="first_name_couple:people:whole",
                action="accepted",
                review_status="complete",
            )
            upgraded = _record_decision_and_learn(
                conn,
                repo_root=root,
                proposal_key="ambig_coline_tom:people:whole",
                action="revised",
                review_status="complete",
                revised_payload={
                    "global": {"people": ["coline_morel", "tom_dupont"]},
                    "new_stubs": [
                        {"collection": "people", "id": "coline_morel", "title": "Coline Morel"},
                        {"collection": "people", "id": "tom_dupont", "title": "Tom Dupont"},
                    ],
                    "review_status": {"people": "complete"},
                },
            )
            self.assertEqual(upgraded, 1)

            sib = conn.execute(
                "SELECT tier, proposed_payload_json FROM proposals WHERE proposal_key = 'ambig_coline_tom_2:people:whole'"
            ).fetchone()
            self.assertEqual(sib["tier"], "partnership_inferred")
            self.assertEqual(
                json.loads(sib["proposed_payload_json"])["global"]["people"],
                ["coline_morel", "tom_dupont"],
            )
            conn.close()

            # 4. Simulate session exit & re-entry: re-running `propose` MUST NOT overwrite human decisions!
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )
            conn = open_workspace_db(db_path)
            dec_after = conn.execute(
                "SELECT decision FROM proposals WHERE proposal_key = 'ambig_coline_tom:people:whole'"
            ).fetchone()["decision"]
            self.assertEqual(dec_after, "revised")
            # Legacy pending verify_empty team proposal was pruned!
            self.assertIsNone(
                conn.execute(
                    "SELECT 1 FROM proposals WHERE proposal_key = 'team_dark_stormy:people:whole'"
                ).fetchone()
            )

            # 5. Add two aerial windows on first_name_couple: accept w1, leave w2 pending -> apply must set aerials: partial!
            with conn:
                upsert_proposal(
                    conn,
                    proposal_key="first_name_couple:aerials:w1",
                    clip_id="first_name_couple",
                    topic="aerials",
                    scope_kind="segment_window",
                    tier="gemini_verified",
                    rung_used=4,
                    confidence=0.91,
                    window_start_sec=30.0,
                    window_end_sec=34.0,
                    proposed_payload={
                        "segments": [{"id": "the_frankie_1", "start_time": "0:30", "end_time": "0:34", "aerials": ["the-frankie"]}],
                        "review_status": {"aerials": "complete"},
                    },
                    signals={},
                )
                upsert_proposal(
                    conn,
                    proposal_key="first_name_couple:aerials:w2",
                    clip_id="first_name_couple",
                    topic="aerials",
                    scope_kind="segment_window",
                    tier="needs_escalation",
                    rung_used=4,
                    confidence=0.60,
                    window_start_sec=55.0,
                    window_end_sec=59.0,
                    proposed_payload={
                        "segments": [{"id": "kaye_flip_2", "start_time": "0:55", "end_time": "0:59", "aerials": ["kaye-flip"]}],
                        "review_status": {"aerials": "complete"},
                    },
                    signals={},
                )
            _record_decision_and_learn(
                conn,
                repo_root=root,
                proposal_key="first_name_couple:aerials:w1",
                action="accepted",
                review_status="complete",
            )
            conn.close()

            # 6. Dry-run apply leaves repo untouched; real apply writes frontmatter + empty-body stubs + review_status
            self.assertEqual(
                tag_clips.main(["apply", "--dry-run", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )
            self.assertFalse((root / "_people" / "tadas_vasiliauskas.md").exists())

            self.assertEqual(
                tag_clips.main(["apply", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )
            self.assertTrue((root / "_people" / "tadas_vasiliauskas.md").is_file())
            self.assertTrue((root / "_people" / "tadas_vasiliauskas.md").read_text(encoding="utf-8").endswith("---\n"))

            fm_couple, _ = load_frontmatter(root / "_clips" / "first_name_couple.md")
            self.assertEqual(fm_couple["people"], ["pamela_gaizutyte", "tadas_vasiliauskas"])
            # Because w2 is still pending, aerials review_status was safely capped at 'partial'!
            self.assertEqual(fm_couple["review_status"], {"people": "complete", "aerials": "partial"})
            self.assertEqual(len(fm_couple["segments"]), 1)

            fm_team, _ = load_frontmatter(root / "_clips" / "team_dark_stormy.md")
            self.assertNotIn("people", fm_team)
            self.assertNotIn("review_status", fm_team)

            # 7. Simulate a second contributor cloning the repo without .tagging/workspace.sqlite3:
            #    status auto-rebuilds SQLite from _clips/*.md and scripts/tagging/data/*.yml!
            db_path_clone = root / ".tagging_clone" / "workspace.sqlite3"
            conn_clone = open_workspace_db(db_path_clone)
            sync_workspace(conn_clone, root)
            dash = get_status_dashboard(conn_clone, topic_filter="people")
            conn_clone.close()
            self.assertEqual(dash["topics"][0]["complete"], 2)

            # 8. Validate all clips pass CI validator
            ps_mod = load_parse_submission_module(root)
            self.assertEqual(ps_mod.validate_all_clips(root), [])

    def test_topic_rules_feedback_persists_confusion_pairs_and_exclusions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            data_dir = root / "scripts" / "tagging" / "data"

            persist_feedback_learning(
                topic="aerials",
                action="revised",
                proposed_payload={"segments": [{"id": "s1", "start_time": "0:10", "end_time": "0:14", "aerials": ["the-frankie"]}]},
                final_payload={"segments": [{"id": "s1", "start_time": "0:10", "end_time": "0:14", "aerials": ["kaye-flip"]}]},
                notes="Face-up hip rotation",
                data_dir=data_dir,
            )
            persist_feedback_learning(
                topic="aerials",
                action="rejected",
                proposed_payload={"segments": [{"id": "s2", "start_time": "0:20", "end_time": "0:24", "aerials": ["the-frankie"]}]},
                final_payload=None,
                reason_code="floor_drop_not_aerial",
                data_dir=data_dir,
            )
            ks = load_knowledge_store(root)
            rules = ks.topic_rules["aerials"]
            self.assertEqual(rules["confusion_pairs"][0]["confused_from"], "the-frankie")
            self.assertEqual(rules["confusion_pairs"][0]["corrected_to"], "kaye-flip")
            self.assertEqual(rules["false_positive_exclusions"][0]["code"], "floor_drop_not_aerial")

    def test_review_studio_http_endpoints(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            db_path = root / ".tagging" / "workspace.sqlite3"
            tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)])

            class LocalTestHandler(StudioHandler):
                pass

            LocalTestHandler.db_path = db_path
            LocalTestHandler.repo_root = root
            LocalTestHandler.initial_topic = "people"
            LocalTestHandler.initial_event = "ilhc_2022"

            srv = ThreadingHTTPServer(("127.0.0.1", 0), LocalTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"
                html = urllib.request.urlopen(f"{base}/", timeout=5).read().decode("utf-8")
                self.assertIn("YT.Player", html)
                self.assertIn("Multi-Topic Tagging Studio", html)

                init_obj = json.loads(urllib.request.urlopen(f"{base}/api/init", timeout=5).read().decode("utf-8"))
                self.assertIn("people", init_obj["topics_meta"])
                self.assertIn("aerials", init_obj["topics_meta"])

                items_obj = json.loads(
                    urllib.request.urlopen(f"{base}/api/items?topic=people&view=pending", timeout=5).read().decode("utf-8")
                )
                self.assertGreaterEqual(len(items_obj["items"]), 4)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_lan_mode_token_cookie_exchange_and_csrf_protection(self) -> None:
        from http.cookiejar import CookieJar
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.error
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler, ensure_studio_token

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            db_path = root / ".tagging" / "workspace.sqlite3"
            token = ensure_studio_token(db_path.parent)
            tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)])

            class LanTestHandler(StudioHandler):
                pass

            LanTestHandler.db_path = db_path
            LanTestHandler.repo_root = root
            LanTestHandler.auth_token = token

            srv = ThreadingHTTPServer(("127.0.0.1", 0), LanTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                base = f"http://127.0.0.1:{port}"

                # 1. Unauthenticated API & root requests are rejected with 401
                with self.assertRaises(urllib.error.HTTPError) as ctx_api:
                    urllib.request.urlopen(f"{base}/api/init", timeout=5)
                self.assertEqual(ctx_api.exception.code, 401)
                ctx_api.exception.close()

                with self.assertRaises(urllib.error.HTTPError) as ctx_root:
                    urllib.request.urlopen(f"{base}/", timeout=5)
                self.assertEqual(ctx_root.exception.code, 401)
                ctx_root.exception.close()

                # 2. Visiting /?token=<token> sets HttpOnly cookie and 303-redirects cleanly to /
                jar = CookieJar()
                opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
                resp = opener.open(f"{base}/?token={token}", timeout=5)
                self.assertEqual(resp.geturl(), f"{base}/")
                self.assertIn("Multi-Topic Tagging Studio", resp.read().decode("utf-8"))

                # 3. Subsequent API calls succeed via cookie without ?token= in URL
                init_data = json.loads(opener.open(f"{base}/api/init", timeout=5).read().decode("utf-8"))
                self.assertIn("people", init_data["topics_meta"])

                # 4. Cross-origin POST CSRF attempt is blocked with 403 Forbidden
                bad_req = urllib.request.Request(
                    f"{base}/api/apply",
                    data=b"{}",
                    headers={"Content-Type": "application/json", "Origin": "http://evil.example:9999"},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_csrf:
                    opener.open(bad_req, timeout=5)
                self.assertEqual(ctx_csrf.exception.code, 403)
                ctx_csrf.exception.close()
            finally:
                srv.shutdown()
                srv.server_close()

            # 5. Service unit printer succeeds
            self.assertEqual(
                tag_clips.main(["service", "print", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )

    def test_multi_suggestion_draft_staging_requires_explicit_overall_accept(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            # Add a clip with TWO close-match name typos ("Feliz Berghall" & "Pamella Gaizutyte")
            (root / "_clips" / "double_typo_couple.md").write_text(
                "---\nlayout: post\ntitle: Camp Hollywood 2016 - Feliz Berghall and Pamella Gaizutyte\n"
                "youtube_id: ggggggggggg\nevent: ilhc_2022\nclip_type: competition\n---\n",
                encoding="utf-8",
            )
            db_path = root / ".tagging" / "workspace.sqlite3"
            tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)])

            class DraftTestHandler(StudioHandler):
                pass

            DraftTestHandler.db_path = db_path
            DraftTestHandler.repo_root = root
            DraftTestHandler.auth_token = None

            srv = ThreadingHTTPServer(("127.0.0.1", 0), DraftTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            def get_pending_item() -> dict | None:
                data = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending",
                        timeout=5,
                    ).read().decode("utf-8")
                )
                return next((x for x in data["items"] if x["clip_id"] == "double_typo_couple"), None)

            try:
                item0 = get_pending_item()
                self.assertIsNotNone(item0)
                assert item0 is not None
                self.assertEqual(len(item0["signals"]["typo_warnings"]), 2)
                self.assertFalse(item0["has_draft_edits"])

                # 1. Click "Use Felix Berghäll" (first suggestion only, approve_now=False) -> stays in Pending!
                res1 = post_json(
                    "/api/edit",
                    {
                        "proposal_key": item0["proposal_key"],
                        "clip_id": "double_typo_couple",
                        "topic": "people",
                        "mode": "whole_clip",
                        "values": ["Felix Berghäll", "Pamella Gaizutyte"],
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                self.assertTrue(res1.get("staged_only"))

                item1 = get_pending_item()
                self.assertIsNotNone(item1)
                assert item1 is not None
                self.assertEqual(item1["decision"], "pending")
                self.assertTrue(item1["has_draft_edits"])
                self.assertEqual(item1["effective_payload"]["global"]["people"], ["felix_berghall", "pamella_gaizutyte"])

                # 2. Click "Use Pamela Gaizutyte" (second suggestion, approve_now=False) -> STILL stays in Pending!
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": item0["proposal_key"],
                        "clip_id": "double_typo_couple",
                        "topic": "people",
                        "mode": "whole_clip",
                        "values": ["Felix Berghäll", "Pamela Gaizutyte"],
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                item2 = get_pending_item()
                self.assertIsNotNone(item2)
                assert item2 is not None
                self.assertEqual(item2["decision"], "pending")
                self.assertEqual(item2["effective_payload"]["global"]["people"], ["felix_berghall", "pamela_gaizutyte"])

                # 3. Now click overall "✓ Complete (A)" -> moves out of Pending into Approved with staged draft preserved!
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": item0["proposal_key"],
                        "clip_id": "double_typo_couple",
                        "topic": "people",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )
                self.assertIsNone(get_pending_item())

                # 4. Test "↩ Pending" undo returns it to Pending with staged draft intact, then re-approve & apply
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": item0["proposal_key"],
                        "clip_id": "double_typo_couple",
                        "topic": "people",
                        "decision": "pending",
                        "review_status": "complete",
                    },
                )
                item_undo = get_pending_item()
                self.assertIsNotNone(item_undo)
                assert item_undo is not None
                self.assertEqual(item_undo["effective_payload"]["global"]["people"], ["felix_berghall", "pamela_gaizutyte"])

                post_json(
                    "/api/decide",
                    {
                        "proposal_key": item0["proposal_key"],
                        "clip_id": "double_typo_couple",
                        "topic": "people",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )
                post_json("/api/apply", {})
            finally:
                srv.shutdown()
                srv.server_close()

            fm, _ = load_frontmatter(root / "_clips" / "double_typo_couple.md")
            self.assertEqual(fm["people"], ["felix_berghall", "pamela_gaizutyte"])
            self.assertEqual(fm["review_status"], {"people": "complete"})
            ks_after = load_knowledge_store(root)
            self.assertEqual(ks_after.aliases.get("feliz berghall"), "felix_berghall")
            self.assertEqual(ks_after.aliases.get("pamella gaizutyte"), "pamela_gaizutyte")

    def test_queued_stubs_badge_and_live_close_match_across_unapplied_clips(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            # Three clips referencing a brand-new dancer not yet in _people/:
            # Clip A: "Austin Neverman and Kali Henson" (exact)
            # Clip B: "Austin Neverman and Kali Henson" (exact duplicate in same unapplied batch)
            # Clip C: "Austin Neverman and Kall Henson" (1-char typo of newly approved Kali Henson!)
            (root / "_clips" / "kali_clip_a.md").write_text(
                "---\nlayout: post\ntitle: Camp Hollywood 2016 - Austin Neverman and Kali Henson\n"
                "youtube_id: hhhhhhhhhhh\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "kali_clip_b.md").write_text(
                "---\nlayout: post\ntitle: ILHC 2022 - Open Classic - Austin Neverman & Kali Henson\n"
                "youtube_id: iiiiiiiiiii\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "kall_clip_c.md").write_text(
                "---\nlayout: post\ntitle: Camp Hollywood 2017 - Austin Neverman and Kall Henson\n"
                "youtube_id: jjjjjjjjjjj\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)])

            class QueuedTestHandler(StudioHandler):
                pass

            QueuedTestHandler.db_path = db_path
            QueuedTestHandler.repo_root = root
            QueuedTestHandler.auth_token = None

            srv = ThreadingHTTPServer(("127.0.0.1", 0), QueuedTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            try:
                # Before approving Clip A, neither austin_neverman nor kali_henson is in queued_stubs
                init_pending = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending", timeout=5
                    ).read().decode("utf-8")
                )
                self.assertEqual(init_pending["queued_stubs"], {})

                # Approve Clip A ("Austin Neverman" + "Kali Henson") without running Apply yet
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": "kali_clip_a:people:whole",
                        "clip_id": "kali_clip_a",
                        "topic": "people",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )

                # Now fetch Pending items:
                # 1) Both austin_neverman and kali_henson appear in `queued_stubs` (renders 🔵 Queued on Clip B!)
                # 2) Clip C ("Kall Henson") dynamically receives a close-match warning pointing to queued `kali_henson`!
                after_a = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending", timeout=5
                    ).read().decode("utf-8")
                )
                self.assertIn("kali_henson", after_a["queued_stubs"])
                self.assertIn("austin_neverman", after_a["queued_stubs"])

                clip_c = next(x for x in after_a["items"] if x["clip_id"] == "kall_clip_c")
                c_warnings = clip_c["signals"].get("typo_warnings") or []
                self.assertTrue(
                    any(
                        w["proposed_slug"] == "kall_henson"
                        and w["close_slug"] == "kali_henson"
                        and w.get("close_source") == "queued"
                        for w in c_warnings
                    )
                )

                # Approve Clip B too, then Apply -> _people/kali_henson.md is created cleanly once with zero errors!
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": "kali_clip_b:people:whole",
                        "clip_id": "kali_clip_b",
                        "topic": "people",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )
                apply_res = post_json("/api/apply", {})
                self.assertEqual(apply_res["errors"], [])
                self.assertEqual(apply_res["created_stubs"].count("_people/kali_henson.md"), 1)
                self.assertEqual(apply_res["created_stubs"].count("_people/austin_neverman.md"), 1)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_corpus_partial_matching_and_web_results_escalation(self) -> None:
        from unittest import mock
        from scripts.tagging.gemini import GeminiValidator

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            # Add corpus people including hyphenated given name & multiple Michaels
            (root / "_people" / "margaux_dours.md").write_text("---\nlayout: post\ntitle: Margaux Dours\n---\n", encoding="utf-8")
            (root / "_people" / "jean_philippe_delort.md").write_text(
                "---\nlayout: post\ntitle: Jean-Philippe Delort\n---\n", encoding="utf-8"
            )
            (root / "_people" / "michael_grosser.md").write_text(
                "---\nlayout: post\ntitle: Michael Grosser\n---\n", encoding="utf-8"
            )
            (root / "_people" / "michael_faltesek.md").write_text(
                "---\nlayout: post\ntitle: Michael Faltesek\n---\n", encoding="utf-8"
            )
            # Tag michael_grosser on an ilhc_2022 clip so event-roster tie-breaking prefers him at ilhc_2022
            (root / "_clips" / "tagged_mg.md").write_text(
                "---\nlayout: post\ntitle: Michael Grosser Demo\nyoutube_id: 11111111111\n"
                "event: ilhc_2022\npeople:\n- michael_grosser\nreview_status:\n  people: complete\n---\n",
                encoding="utf-8",
            )
            # Hyphenated first-name clip: must match jean_philippe_delort, NOT create a 1-token `jean_philippe` stub!
            (root / "_clips" / "hyphen_jp.md").write_text(
                "---\nlayout: post\ntitle: '3rd Place: Margaux & Jean-Philippe - All-Star Classic Lindy Hop - ILHC 2022'\n"
                "youtube_id: 22222222222\nevent: ilhc_2022\nclip_type: competition\n---\n",
                encoding="utf-8",
            )
            # Nickname + event-roster partial match ("Mike" -> michael_grosser at ilhc_2022) + unmatched first name ("Ioanna")
            (root / "_clips" / "partial_ioanna_mike.md").write_text(
                "---\nlayout: post\ntitle: '1st Place: Ioanna & Mike - Open Draw Finals - ILHC 2022'\n"
                "youtube_id: 33333333333\nevent: ilhc_2022\nclip_type: competition\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )

            conn = open_workspace_db(db_path)
            jp_row = conn.execute(
                "SELECT tier, proposed_payload_json FROM proposals WHERE proposal_key = 'hyphen_jp:people:whole'"
            ).fetchone()
            self.assertEqual(jp_row["tier"], "partnership_inferred")
            jp_pay = json.loads(jp_row["proposed_payload_json"])
            self.assertEqual(jp_pay["global"]["people"], ["margaux_dours", "jean_philippe_delort"])
            self.assertNotIn("new_stubs", jp_pay)

            im_row = conn.execute(
                "SELECT tier, proposed_review_status, proposed_payload_json, signals_json "
                "FROM proposals WHERE proposal_key = 'partial_ioanna_mike:people:whole'"
            ).fetchone()
            self.assertEqual(im_row["tier"], "needs_escalation")
            self.assertEqual(im_row["proposed_review_status"], "partial")
            im_pay = json.loads(im_row["proposed_payload_json"])
            self.assertEqual(im_pay["global"]["people"], ["michael_grosser"])
            im_sig = json.loads(im_row["signals_json"])
            self.assertEqual(im_sig["unmatched_tokens"], ["Ioanna"])
            mike_opts = [o["id"] for o in im_sig["slot_candidates"][1]["options"]]
            self.assertIn("michael_grosser", mike_opts)
            self.assertIn("michael_faltesek", mike_opts)

            # Test `--escalate web` Google Search event competition results grounding
            captured_payloads: list[dict] = []

            def fake_rest_json(self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 120) -> dict:
                captured_payloads.append(payload or {})
                return {
                    "output_text": json.dumps(
                        {
                            "matched_in_results": True,
                            "identified_full_names": ["Ioanna Papadopoulou", "Michael Grosser"],
                            "unresolved_first_names": [],
                            "matched_result_entry": "Open Draw Finals — 1st Place: Ioanna Papadopoulou & Michael Grosser",
                            "source_url": "https://ilhc.com/2022-results",
                            "evidence": "Listed under ILHC 2022 Open Draw Finals 1st Place on ilhc.com.",
                        }
                    ),
                    "steps": [
                        {
                            "type": "model_output",
                            "content": [
                                {
                                    "type": "text",
                                    "text": "{}",
                                    "annotations": [{"url": "https://ilhc.com/2022-results", "title": "ILHC 2022 Results"}],
                                }
                            ],
                        }
                    ],
                    "usage": {"total_tokens": 420},
                }

            with mock.patch.object(GeminiValidator, "_rest_json", new=fake_rest_json):
                ks = load_knowledge_store(root)
                gem = GeminiValidator(conn, "test-dummy-key")
                run_proposer_for_topic(
                    conn,
                    ks,
                    topic="people",
                    repo_root=root,
                    event_id="ilhc_2022",
                    escalate="web",
                    gemini=gem,
                )

            self.assertTrue(any({"type": "google_search"} in (p.get("tools") or []) for p in captured_payloads))
            self.assertTrue(any("competition results" in str(p.get("input", "")).lower() for p in captured_payloads))

            im_after = conn.execute(
                "SELECT tier, proposed_review_status, proposed_payload_json, signals_json "
                "FROM proposals WHERE proposal_key = 'partial_ioanna_mike:people:whole'"
            ).fetchone()
            self.assertEqual(im_after["tier"], "gemini_verified")
            self.assertEqual(im_after["proposed_review_status"], "complete")
            im_after_pay = json.loads(im_after["proposed_payload_json"])
            self.assertEqual(im_after_pay["global"]["people"], ["ioanna_papadopoulou", "michael_grosser"])
            self.assertEqual(
                json.loads(im_after["signals_json"])["gemini_web_results"]["source_url"],
                "https://ilhc.com/2022-results",
            )
            conn.close()

    def test_backup_video_range_streaming_and_yt_cookies_metadata_fetch(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        from unittest import mock
        import urllib.error
        import urllib.request
        from scripts.tagging.db import open_workspace_db, resolve_yt_cookies_path
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            (root / "backup").mkdir()
            sample_bytes = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
            # Seed local backup file for `first_name_couple` (youtube_id: bbbbbbbbbbb)
            (root / "backup" / "bbbbbbbbbbb.mp4").write_bytes(sample_bytes)

            cookies_file = root / "yt-cookies.txt"
            cookies_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            self.assertEqual(resolve_yt_cookies_path(cookies_file), cookies_file)
            # Missing cookies file must never fail — gracefully returns None
            self.assertIsNone(resolve_yt_cookies_path(root / "nonexistent-cookies.txt"))
            self.assertIsNone(resolve_yt_cookies_path(None, use_default=False))

            db_path = root / ".tagging" / "workspace.sqlite3"
            self.assertEqual(
                tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(root)]),
                0,
            )

            class LocalHandler(StudioHandler):
                pass

            LocalHandler.db_path = db_path
            LocalHandler.repo_root = root
            LocalHandler.initial_topic = "people"
            LocalHandler.initial_event = ""
            LocalHandler.auth_token = None
            LocalHandler.cookies_path = cookies_file
            LocalHandler.use_default_cookies = False

            srv = ThreadingHTTPServer(("127.0.0.1", 0), LocalHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. /api/items exposes has_local_backup + local_backup_ext
                items_resp = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending", timeout=5
                    ).read().decode("utf-8")
                )
                with_backup = next(x for x in items_resp["items"] if x["clip_id"] == "first_name_couple")
                without_backup = next(x for x in items_resp["items"] if x["clip_id"] == "ambig_coline_tom")
                self.assertTrue(with_backup["has_local_backup"])
                self.assertEqual(with_backup["local_backup_ext"], ".mp4")
                self.assertFalse(without_backup["has_local_backup"])

                # 2. Full 200 OK stream + 206 Partial Content Range stream + 416 invalid range + 404 missing backup
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/backup-video/first_name_couple", timeout=5
                ) as full_r:
                    self.assertEqual(full_r.status, 200)
                    self.assertEqual(full_r.headers.get("Accept-Ranges"), "bytes")
                    self.assertEqual(full_r.read(), sample_bytes)

                range_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-video/first_name_couple",
                    headers={"Range": "bytes=4-9"},
                )
                with urllib.request.urlopen(range_req, timeout=5) as part_r:
                    self.assertEqual(part_r.status, 206)
                    self.assertEqual(part_r.headers.get("Content-Range"), f"bytes 4-9/{len(sample_bytes)}")
                    self.assertEqual(part_r.read(), b"456789")

                bad_range = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-video/first_name_couple",
                    headers={"Range": "bytes=999-1005"},
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx_416:
                    urllib.request.urlopen(bad_range, timeout=5)
                self.assertEqual(ctx_416.exception.code, 416)
                ctx_416.exception.close()

                with self.assertRaises(urllib.error.HTTPError) as ctx_404:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/backup-video/ambig_coline_tom", timeout=5)
                self.assertEqual(ctx_404.exception.code, 404)
                ctx_404.exception.close()

                # 2b. Newly downloaded ./backup/ files added AFTER initial sync/propose (with unchanged .md SHA-256)
                #     are detected live by /api/init, /api/items, /api/backup-video, and `tag_clips.py sync`
                root_html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
                self.assertIn("[hidden] { display: none !important; }", root_html)

                late_mkv_bytes = b"\x1a\x45\xdf\xa3matroska-late-download"
                (root / "backup" / "ccccccccccc.mkv").write_bytes(late_mkv_bytes)

                init_live = json.loads(
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/api/init", timeout=5).read().decode("utf-8")
                )
                self.assertEqual(init_live["local_backups_count"], 2)

                items_live = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending", timeout=5
                    ).read().decode("utf-8")
                )
                coline_live = next(x for x in items_live["items"] if x["clip_id"] == "ambig_coline_tom")
                self.assertTrue(coline_live["has_local_backup"])
                self.assertEqual(coline_live["local_backup_ext"], ".mkv")

                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/api/backup-video/ambig_coline_tom", timeout=5
                ) as late_r:
                    self.assertEqual(late_r.status, 200)
                    self.assertEqual(late_r.headers.get("Content-Type"), "video/x-matroska")
                    self.assertEqual(late_r.read(), late_mkv_bytes)

                # Also verify `sync` updates SQLite `local_backup_relpath` when .md SHA-256 has not changed
                (root / "backup" / "aaaaaaaaaaa.webm").write_bytes(b"webm-late-sync")
                self.assertEqual(
                    tag_clips.main(["sync", "--db", str(db_path), "--root-dir", str(root)]),
                    0,
                )
                check_conn = open_workspace_db(db_path)
                try:
                    fn_row = check_conn.execute(
                        "SELECT local_backup_relpath FROM clips WHERE clip_id = 'full_name_couple'"
                    ).fetchone()
                    self.assertEqual(fn_row["local_backup_relpath"], "backup/aaaaaaaaaaa.webm")
                finally:
                    check_conn.close()

                # 3. POST /api/fetch-yt passes cookies_path to fetch_yt_description and upgrades pending first-name clip
                seen_cookies: list[Path | None] = []

                def fake_fetch_yt(yt_id: str, *, cookies_path: Path | None = None, repo_root: Path = root):
                    seen_cookies.append(cookies_path)
                    if yt_id == "ccccccccccc":
                        return (
                            {
                                "description": "Dancers: Coline Morel and Tom Dupont at ILHC 2022.",
                                "duration_sec": 120,
                                "channel": "ILHC",
                                "chapters": [],
                            },
                            None,
                        )
                    return ({"description": "", "duration_sec": 90, "channel": "ILHC", "chapters": []}, None)

                with mock.patch("scripts.tagging.review_ui.fetch_yt_description", side_effect=fake_fetch_yt):
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/fetch-yt",
                        data=json.dumps({"event_id": "ilhc_2022", "limit": 10}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    yt_res = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

                self.assertTrue(all(c == cookies_file for c in seen_cookies))
                self.assertEqual(yt_res["cookies_used"], str(cookies_file))
                self.assertGreaterEqual(yt_res["auto_upgraded"], 1)

                # If yt-cookies.txt is later removed while the server is running, /api/fetch-yt still works cleanly
                cookies_file.unlink()
                seen_cookies.clear()
                with mock.patch("scripts.tagging.review_ui.fetch_yt_description", side_effect=fake_fetch_yt):
                    req2 = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/fetch-yt",
                        data=json.dumps({"limit": 10}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    yt_res2 = json.loads(urllib.request.urlopen(req2, timeout=5).read().decode("utf-8"))
                self.assertIsNone(yt_res2["cookies_used"])
                self.assertTrue(all(c is None for c in seen_cookies))

                upgraded_items = json.loads(
                    urllib.request.urlopen(
                        f"http://127.0.0.1:{port}/api/items?topic=people&view=pending", timeout=5
                    ).read().decode("utf-8")
                )["items"]
                coline_row = next(x for x in upgraded_items if x["clip_id"] == "ambig_coline_tom")
                self.assertEqual(coline_row["tier"], "high_confidence")
                self.assertEqual(
                    coline_row["effective_payload"]["global"]["people"],
                    ["coline_morel", "tom_dupont"],
                )
            finally:
                srv.shutdown()
                srv.server_close()

    def test_youtube_url_first_priority_and_local_backup_fallback(self) -> None:
        from unittest import mock
        from scripts.tagging.gemini import GeminiValidator
        from scripts.tagging.topics.aerials import propose_aerials_for_clip

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            (root / "backup").mkdir()
            # Create a >14 MB fake local .mkv backup so Files API upload would be triggered if local took priority
            local_mkv = root / "backup" / "ccccccccccc.mkv"
            local_mkv.write_bytes(b"\x00" * (15 * 1024 * 1024))

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            ks = load_knowledge_store(root)
            gem = GeminiValidator(conn, "test-dummy-key")

            sent_payloads: list[dict] = []

            def fake_rest_ok(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                sent_payloads.append(payload or {})
                return {
                    "output_text": json.dumps(
                        {
                            "dancer_arrangement": "two_dancers",
                            "on_screen_text": "Coline Morel & Tom Dupont",
                            "mc_announced_names": "Coline Morel and Tom Dupont",
                            "competition_results_match": "",
                            "source_url": "",
                            "visual_cue": "Title card at 0:04",
                            "identified_full_names": ["Coline Morel", "Tom Dupont"],
                            "unresolved_first_names": [],
                            "evidence": "On-screen lower third",
                        }
                    ),
                    "usage": {"total_tokens": 310},
                }

            # 1. Public YouTube clip WITH a 15 MB local .mkv backup -> sends YouTube URL directly (0 local uploads!)
            with (
                mock.patch.object(GeminiValidator, "_rest_json", new=fake_rest_ok),
                mock.patch.object(
                    GeminiValidator,
                    "ensure_uploaded_file_uri",
                    side_effect=AssertionError("Must not upload local backup when YouTube URL succeeds!"),
                ),
            ):
                intro = gem.inspect_people_intro_video(
                    clip_id="ambig_coline_tom",
                    youtube_id="ccccccccccc",
                    local_video_path=local_mkv,
                    title="1st Place: Coline & Tom - Open Lindy Hop Draw Finals - ILHC 2022",
                    description="",
                    event_id="ilhc_2022",
                    candidate_hint="",
                )

            self.assertEqual(intro["identified_full_names"], ["Coline Morel", "Tom Dupont"])
            self.assertEqual(len(sent_payloads), 1)
            vid_part = sent_payloads[0]["input"][0]
            self.assertEqual(vid_part["uri"], "https://www.youtube.com/watch?v=ccccccccccc")
            self.assertEqual(vid_part["processing"]["end_offset"], "35s")

            # 2. Aerials `--escalate video` WITH a local .mkv backup -> skips `gemini-decision-1` upload and uses YouTube URL!
            aerial_calls: list[tuple[str, dict]] = []

            def fake_aerial_rest(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                aerial_calls.append((url, payload or {}))
                prompt_txt = (payload or {}).get("input", [{}, {}])[1].get("text", "")
                if "Locate every partner AERIAL" in prompt_txt:
                    return {
                        "output_text": json.dumps(
                            {"windows": [{"start_sec": 18.0, "end_sec": 21.5, "kinematic_summary": "Hip flip"}]}
                        ),
                        "usage": {"total_tokens": 250},
                    }
                return {
                    "output_text": json.dumps(
                        {
                            "is_valid_aerial": True,
                            "primary_aerial_id": "kaye-flip",
                            "refined_start_sec": 18.2,
                            "refined_end_sec": 21.2,
                            "confidence": 0.92,
                            "candidate_options": ["kaye-flip"],
                            "visual_cue": "Rotation over hip",
                        }
                    ),
                    "usage": {"total_tokens": 180},
                }

            clip_row = dict(conn.execute("SELECT * FROM clips WHERE clip_id = 'ambig_coline_tom'").fetchone())
            with (
                mock.patch.object(GeminiValidator, "_rest_json", new=fake_aerial_rest),
                mock.patch.object(
                    GeminiValidator,
                    "ensure_uploaded_file_uri",
                    side_effect=AssertionError("Must not upload local backup for aerials when YouTube URL exists!"),
                ),
            ):
                a_drafts = propose_aerials_for_clip(
                    clip_row, ks, repo_root=root, escalate="video", gemini=gem
                )

            self.assertEqual(len(a_drafts), 1)
            self.assertTrue(all("/v1beta/interactions" in u for u, _ in aerial_calls))
            self.assertTrue(
                all(p["input"][0]["uri"] == "https://www.youtube.com/watch?v=ccccccccccc" for _, p in aerial_calls)
            )

            # 3. Unlisted/private/removed YouTube URL (HTTP 403) -> automatically falls back to uploading ./backup/!
            fallback_uris: list[str] = []

            def fake_unlisted_yt_rest(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                v_uri = ((payload or {}).get("input") or [{}])[0].get("uri", "")
                fallback_uris.append(v_uri)
                if "youtube.com" in v_uri:
                    raise RuntimeError("Gemini API HTTP 403: YouTube video is private or unlisted")
                return {
                    "output_text": json.dumps(
                        {
                            "dancer_arrangement": "two_dancers",
                            "on_screen_text": "",
                            "mc_announced_names": "Pamela Gaizutyte and Tadas Vasiliauskas",
                            "competition_results_match": "",
                            "source_url": "",
                            "visual_cue": "",
                            "identified_full_names": ["Pamela Gaizutyte", "Tadas Vasiliauskas"],
                            "unresolved_first_names": [],
                            "evidence": "Fallback local file",
                        }
                    ),
                    "usage": {"total_tokens": 290},
                }

            with (
                mock.patch.object(GeminiValidator, "_rest_json", new=fake_unlisted_yt_rest),
                mock.patch.object(
                    GeminiValidator,
                    "ensure_uploaded_file_uri",
                    return_value=("https://generativelanguage.googleapis.com/v1beta/files/fb123", "video/webm"),
                ) as mock_upload,
            ):
                fb_res = gem.inspect_people_intro_video(
                    clip_id="first_name_couple",
                    youtube_id="bbbbbbbbbbb",
                    local_video_path=local_mkv,
                    title="Unlisted clip",
                    description="",
                    event_id="ilhc_2022",
                    candidate_hint="",
                )

            self.assertEqual(fb_res["identified_full_names"], ["Pamela Gaizutyte", "Tadas Vasiliauskas"])
            mock_upload.assert_called_once_with(local_mkv)
            self.assertEqual(fallback_uris[-1], "https://generativelanguage.googleapis.com/v1beta/files/fb123")
            conn.close()

    def test_non_overlapping_batch_queue_and_in_process_view_for_web_and_video(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import time
        from unittest import mock
        import urllib.request
        from scripts.tagging.gemini import GeminiValidator
        from scripts.tagging.review_ui import EscalationJobManager, StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            # Add 2 more unresolved first-name couple clips so we have 5 total eligible non-high_confidence clips:
            # 4 `needs_escalation` (`ambig_coline_tom`, `ambig_coline_tom_2`, `ambig_pair_3`, `ambig_pair_4`)
            # + 1 `partnership_inferred` (`first_name_couple`). (`full_name_couple` is `high_confidence` and skipped!)
            (root / "_clips" / "ambig_pair_3.md").write_text(
                "---\nlayout: post\ntitle: Alex & Sam - Open Classic - ILHC 2022\n"
                "youtube_id: kkkkkkkkkkk\nevent: ilhc_2022\nclip_type: competition\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "ambig_pair_4.md").write_text(
                "---\nlayout: post\ntitle: Robin & Jordan - Open Showcase - ILHC 2022\n"
                "youtube_id: mmmmmmmmmmm\nevent: ilhc_2022\nclip_type: competition\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            sync_conn = open_workspace_db(db_path)
            sync_workspace(sync_conn, root)
            sync_conn.close()

            gate = threading.Event()
            two_running = threading.Event()
            started_lock = threading.Lock()
            started_count = 0

            def gated_rest_json(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                nonlocal started_count
                with started_lock:
                    started_count += 1
                    if started_count >= 2:
                        two_running.set()
                gate.wait(timeout=5.0)
                tools = (payload or {}).get("tools") or []
                inp = (payload or {}).get("input")
                is_video = isinstance(inp, list) and any(isinstance(p, dict) and p.get("type") == "video" for p in inp)
                if is_video:
                    return {
                        "output_text": json.dumps(
                            {
                                "dancer_arrangement": "two_dancers",
                                "on_screen_text": "Coline Morel & Tom Dupont",
                                "mc_announced_names": "",
                                "competition_results_match": "",
                                "source_url": "",
                                "visual_cue": "Lower third",
                                "identified_full_names": ["Coline Morel", "Tom Dupont"],
                                "unresolved_first_names": [],
                                "evidence": "Title card",
                            }
                        ),
                        "usage": {"total_tokens": 200},
                    }
                self.assertTrue(any(t.get("type") == "google_search" for t in tools))
                return {
                    "output_text": json.dumps(
                        {
                            "matched_in_results": True,
                            "identified_full_names": ["Pamela Gaizutyte", "Tadas Vasiliauskas"],
                            "unresolved_first_names": [],
                            "matched_result_entry": "1st: Pamela Gaizutyte & Tadas Vasiliauskas",
                            "source_url": "https://ilhc.com/results",
                            "evidence": "Official results",
                        }
                    ),
                    "usage": {"total_tokens": 150},
                }

            class BatchTestHandler(StudioHandler):
                pass

            BatchTestHandler.db_path = db_path
            BatchTestHandler.repo_root = root
            BatchTestHandler.auth_token = None
            # Use max_workers=2 so queueing 5 items deterministically holds 2 in `running` and 3 in `queued`
            BatchTestHandler.job_manager = EscalationJobManager(db_path, root, max_workers=2)

            srv = ThreadingHTTPServer(("127.0.0.1", 0), BatchTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            def get_json(path: str) -> dict:
                return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read().decode("utf-8"))

            try:
                with mock.patch.object(GeminiValidator, "_rest_json", new=gated_rest_json):
                    # 1. First click on `✨ Video (+15)` (with limit=2): auto-seeds Rung-1 proposals, skips `full_name_couple`, queues 2 unique clips
                    b1 = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "video", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    self.assertEqual(b1["queued_added"], 2)
                    self.assertEqual(b1["remaining_eligible"], 3)
                    c_batch1 = set(b1["queued_clip_ids"])
                    self.assertEqual(len(c_batch1), 2)
                    self.assertNotIn("full_name_couple", c_batch1)

                    # 2. Second click on `✨ Video (+15)` while batch 1 is still active: queues 2 brand-new unique clips (ZERO overlap!)
                    b2 = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "video", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    self.assertEqual(b2["queued_added"], 2)
                    self.assertEqual(b2["remaining_eligible"], 1)
                    c_batch2 = set(b2["queued_clip_ids"])
                    self.assertEqual(len(c_batch2), 2)
                    self.assertTrue(c_batch1.isdisjoint(c_batch2))

                    # 3. Click `🌐 Web (+15)` while those 4 video jobs are active: queues ONLY the 1 remaining clip (ZERO overlap across web & video!)
                    b3 = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "web", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    self.assertEqual(b3["queued_added"], 1)
                    self.assertEqual(b3["remaining_eligible"], 0)
                    c_batch3 = set(b3["queued_clip_ids"])
                    self.assertTrue(c_batch3.isdisjoint(c_batch1 | c_batch2))

                    # 4. Fourth click when all 5 eligible clips are already active: queues 0
                    b4 = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "video", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    self.assertEqual(b4["queued_added"], 0)
                    self.assertEqual(b4["remaining_eligible"], 0)

                    # Wait until both worker threads have picked up their running jobs
                    self.assertTrue(two_running.wait(timeout=3.0))

                    # 5. Inspect `/api/jobs` and `/api/items?topic=people&view=in_process`: shows BOTH web and video jobs!
                    jobs_live = get_json("/api/jobs")
                    self.assertEqual(jobs_live["summary"]["running"], 2)
                    self.assertEqual(jobs_live["summary"]["queued"], 3)
                    self.assertEqual(jobs_live["summary"]["queued_web"], 1)
                    self.assertEqual(jobs_live["summary"]["in_process_total"], 5)
                    self.assertTrue(all("_api_key" not in j for j in jobs_live["jobs"]))

                    in_proc = get_json("/api/items?topic=people&view=in_process")
                    self.assertEqual(in_proc["counts"]["in_process"], 5)
                    self.assertEqual(len(in_proc["items"]), 5)
                    modes_seen = {it["job_info"]["mode"] for it in in_proc["items"]}
                    statuses_seen = {it["job_info"]["status"] for it in in_proc["items"]}
                    self.assertEqual(modes_seen, {"video", "web"})
                    self.assertEqual(statuses_seen, {"running", "queued"})

                    # 6. Cancel the queued `web` job individually -> drops in_process_total to 4 and makes that clip eligible again!
                    web_job = next(j for j in jobs_live["jobs"] if j["mode"] == "web" and j["status"] == "queued")
                    c_res = post_json("/api/jobs/cancel", {"job_id": web_job["job_id"]})
                    self.assertEqual(c_res["cancelled"], 1)
                    self.assertEqual(c_res["jobs_snapshot"]["summary"]["in_process_total"], 4)

                    # Re-queueing `web` now picks that cancelled clip right back up
                    b_requeue = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "web", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    self.assertEqual(b_requeue["queued_added"], 1)
                    self.assertEqual(b_requeue["queued_clip_ids"], [web_job["clip_id"]])

                    # 7. Release gate so all 5 jobs complete -> verify `In Process` transitions to `completed`
                    gate.set()
                    deadline = time.time() + 5.0
                    while time.time() < deadline:
                        snap_done = get_json("/api/jobs")
                        if snap_done["summary"]["in_process_total"] == 0 and snap_done["summary"]["completed"] == 5:
                            break
                        time.sleep(0.05)

                    snap_done = get_json("/api/jobs")
                    self.assertEqual(snap_done["summary"]["in_process_total"], 0)
                    self.assertEqual(snap_done["summary"]["completed"], 5)
                    self.assertEqual(snap_done["summary"]["errors"], 0)

                    # Re-clicking batch after completion STILL queues 0 because all 5 clips now have gemini_intro / gemini_web_results!
                    b_after = post_json(
                        "/api/queue-escalations",
                        {"topic": "people", "mode": "video", "limit": 2, "api_key": "dummy-test-key"},
                    )
                    # Only the 1 clip that ran `web` (without `gemini_intro`) would be eligible if still unresolved,
                    # except `web` upgraded it to `gemini_verified` — so 0 clips remain eligible!
                    self.assertEqual(b_after["queued_added"], 0)

                    in_proc_done = get_json("/api/items?topic=people&view=in_process")
                    self.assertEqual(len(in_proc_done["items"]), 5)
                    self.assertTrue(all(it["job_info"]["status"] == "completed" for it in in_proc_done["items"]))

                    # Clear finished history
                    clr = post_json("/api/jobs/cancel", {"clear_finished": True})
                    self.assertEqual(clr["cleared"], 5)
                    self.assertEqual(clr["jobs_snapshot"]["summary"]["completed"], 0)
            finally:
                gate.set()
                if BatchTestHandler.job_manager is not None:
                    BatchTestHandler.job_manager.shutdown()
                srv.shutdown()
                srv.server_close()

    def test_worktree_external_and_symlinked_backup_streaming_and_youtube_data_api_sync(self) -> None:
        from http.server import ThreadingHTTPServer
        import os
        import threading
        from unittest import mock
        import urllib.error
        import urllib.request
        from scripts.tagging.db import fetch_yt_description, open_workspace_db
        from scripts.tagging.review_ui import StudioHandler, ensure_studio_token

        with tempfile.TemporaryDirectory() as tmp:
            base_tmp = Path(tmp)
            # 1. Create a main repo with `backup/bbbbbbbbbbb.mp4` AND an external shared backup dir with `ccccccccccc.mp4`
            main_repo = base_tmp / "main_checkout"
            (main_repo / ".git" / "worktrees" / "bot_wt").mkdir(parents=True)
            (main_repo / ".git" / "worktrees" / "bot_wt" / "commondir").write_text("../..\n", encoding="utf-8")
            (main_repo / "backup").mkdir()
            main_vid_bytes = b"MAIN-WORKTREE-MP4-BYTES"
            (main_repo / "backup" / "bbbbbbbbbbb.mp4").write_bytes(main_vid_bytes)

            wt_root = base_tmp / "worktrees" / "bot_wt"
            wt_root.mkdir(parents=True)
            _seed_temp_repo(wt_root)
            (wt_root / ".git").write_text(
                f"gitdir: {main_repo / '.git' / 'worktrees' / 'bot_wt'}\n",
                encoding="utf-8",
            )
            db_path = wt_root / ".tagging" / "workspace.sqlite3"

            # 2. Test `tag_clips.py sync --fetch-yt --youtube-api-key ...` in worktree:
            #    - Auto-discovers `main_checkout/backup/bbbbbbbbbbb.mp4`
            #    - Batch-fetches YouTube descriptions via official Data API v3 without touching yt-dlp!
            def fake_yt_api_urlopen(req: urllib.request.Request, timeout: int = 30):
                self.assertEqual(req.get_header("X-goog-api-key"), "studio-yt-api-key")
                self.assertIn("/youtube/v3/videos", req.full_url)
                resp_obj = {
                    "items": [
                        {
                            "id": "ccccccccccc",
                            "snippet": {
                                "title": "1st Place: Coline & Tom",
                                "description": "Dancers: Coline Morel & Tom Dupont\n0:00 Intro\n0:20 Spotlight",
                                "channelTitle": "ILHC",
                            },
                            "contentDetails": {"duration": "PT2M10S"},
                            "status": {"privacyStatus": "public"},
                        },
                        {
                            "id": "bbbbbbbbbbb",
                            "snippet": {
                                "title": "1st Place: Pamela & Tadas",
                                "description": "Pamela Gaizutyte and Tadas Vasiliauskas",
                                "channelTitle": "ILHC",
                            },
                            "contentDetails": {"duration": "PT3M00S"},
                            "status": {"privacyStatus": "public"},
                        },
                    ]
                }
                resp = mock.MagicMock()
                resp.read.return_value = json.dumps(resp_obj).encode("utf-8")
                resp.__enter__.return_value = resp
                return resp

            with (
                mock.patch.dict(os.environ, {}, clear=False),
                mock.patch("scripts.youtube_api.urllib.request.urlopen", side_effect=fake_yt_api_urlopen),
                mock.patch(
                    "scripts.tagging.db._run_yt_description_once",
                    side_effect=AssertionError("yt-dlp must not run when YouTube Data API v3 key is provided!"),
                ),
            ):
                os.environ.pop("LINDY_BACKUP_DIR", None)
                self.assertEqual(
                    tag_clips.main(
                        [
                            "sync",
                            "--fetch-yt",
                            "--youtube-api-key",
                            "studio-yt-api-key",
                            "--db",
                            str(db_path),
                            "--root-dir",
                            str(wt_root),
                        ]
                    ),
                    0,
                )
                self.assertEqual(
                    tag_clips.main(["propose", "--topic", "people", "--db", str(db_path), "--root-dir", str(wt_root)]),
                    0,
                )

            # Verify Coline & Tom resolved to high_confidence from the Data API v3 description!
            conn = open_workspace_db(db_path)
            coline_prop = conn.execute(
                "SELECT tier, proposed_payload_json FROM proposals WHERE proposal_key = 'ambig_coline_tom:people:whole'"
            ).fetchone()
            self.assertEqual(coline_prop["tier"], "high_confidence")
            self.assertEqual(
                json.loads(coline_prop["proposed_payload_json"])["global"]["people"],
                ["coline_morel", "tom_dupont"],
            )
            conn.close()

            # 3. Verify `fetch_yt_description` does NOT double-hit unauthenticated when cookies hit a bot wall!
            cookies_f = base_tmp / "dummy-cookies.txt"
            cookies_f.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            yt_dlp_attempts: list[Path | None] = []

            def fake_bot_once(url: str, *, active_cookies: Path | None, repo_root: Path):
                yt_dlp_attempts.append(active_cookies)
                return None, "ERROR: [youtube] ddddddddddd: Sign in to confirm you're not a bot"

            with mock.patch("scripts.tagging.db._run_yt_description_once", side_effect=fake_bot_once):
                info_bot, err_bot = fetch_yt_description(
                    "ddddddddddd",
                    cookies_path=cookies_f,
                    repo_root=wt_root,
                    use_youtube_api=False,
                )
            self.assertIsNone(info_bot)
            self.assertIn("not a bot", err_bot or "")
            self.assertEqual(len(yt_dlp_attempts), 1)

            # 4. Start StudioHandler WITH LAN auth_token enabled and verify:
            #    - Worktree auto-discovered `main_checkout/backup/bbbbbbbbbbb.mp4` streams via /api/backup-video & /api/backup-by-yt
            #    - Localhost Jekyll preview (`Origin: http://localhost:4000`) can fetch /api/backup-index & /api/backup-by-yt on loopback
            #    - Symlinked `./backup` pointing outside `wt_root` ALSO passes path-confinement and streams cleanly
            #    - `/api/fetch-yt` circuit-breaks after 1 clip when yt-dlp hits a bot wall!
            token = ensure_studio_token(db_path.parent)

            class WtStudioHandler(StudioHandler):
                pass

            WtStudioHandler.db_path = db_path
            WtStudioHandler.repo_root = wt_root
            WtStudioHandler.backup_dir = None
            WtStudioHandler.auth_token = token
            WtStudioHandler.youtube_api_key = None
            WtStudioHandler.use_youtube_api = False
            WtStudioHandler.yt_dlp_sleep_sec = 0.0

            srv = ThreadingHTTPServer(("127.0.0.1", 0), WtStudioHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # Loopback client from `http://localhost:4000` accesses `/api/backup-index` & `/api/backup-by-yt/bbbbbbbbbbb`
                idx_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-index",
                    headers={"Origin": "http://localhost:4000"},
                )
                with urllib.request.urlopen(idx_req, timeout=5) as r_idx:
                    self.assertEqual(r_idx.headers.get("Access-Control-Allow-Origin"), "http://localhost:4000")
                    idx_obj = json.loads(r_idx.read().decode("utf-8"))
                    self.assertEqual(idx_obj["count"], 1)
                    self.assertEqual(idx_obj["backups"], {"bbbbbbbbbbb": ".mp4"})

                by_yt_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-by-yt/bbbbbbbbbbb",
                    headers={"Range": "bytes=0-3", "Origin": "http://localhost:4000"},
                )
                with urllib.request.urlopen(by_yt_req, timeout=5) as r_by_yt:
                    self.assertEqual(r_by_yt.status, 206)
                    self.assertEqual(r_by_yt.headers.get("Access-Control-Allow-Origin"), "http://localhost:4000")
                    self.assertEqual(r_by_yt.read(), b"MAIN")

                # Authenticated Studio `/api/backup-video/first_name_couple` streams worktree backup cleanly
                auth_vid_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-video/first_name_couple",
                    headers={"X-Studio-Token": token},
                )
                with urllib.request.urlopen(auth_vid_req, timeout=5) as r_auth_vid:
                    self.assertEqual(r_auth_vid.status, 200)
                    self.assertEqual(r_auth_vid.read(), main_vid_bytes)

                # Symlinked `wt_root/backup -> external_dir` also streams without 404 confinement failure
                ext_dir = base_tmp / "external_drive_backups"
                ext_dir.mkdir()
                (ext_dir / "ccccccccccc.mp4").write_bytes(b"EXTERNAL-SYMLINK-MP4")
                (wt_root / "backup").symlink_to(ext_dir, target_is_directory=True)

                sym_req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/backup-video/ambig_coline_tom",
                    headers={"X-Studio-Token": token},
                )
                with urllib.request.urlopen(sym_req, timeout=5) as r_sym:
                    self.assertEqual(r_sym.status, 200)
                    self.assertEqual(r_sym.read(), b"EXTERNAL-SYMLINK-MP4")

                # `/api/fetch-yt` circuit-breaks immediately on first bot-wall error instead of hammering all remaining clips
                studio_html = urllib.request.urlopen(
                    urllib.request.Request(f"http://127.0.0.1:{port}/", headers={"X-Studio-Token": token}),
                    timeout=5,
                ).read().decode("utf-8")
                self.assertIn('id="ytApiKeyReminder"', studio_html)
                self.assertIn('id="inpYtApiKey"', studio_html)
                self.assertIn("developers.google.com/youtube/v3/getting-started", studio_html)
                self.assertIn("console.cloud.google.com/apis/library/youtube.googleapis.com", studio_html)

                init_unset = json.loads(
                    urllib.request.urlopen(
                        urllib.request.Request(f"http://127.0.0.1:{port}/api/init", headers={"X-Studio-Token": token}),
                        timeout=5,
                    ).read().decode("utf-8")
                )
                self.assertFalse(init_unset["youtube_data_api_enabled"])
                self.assertTrue(init_unset["youtube_data_api_disabled"])

                fetch_calls = 0

                def fake_studio_bot_fetch(yt_id: str, **_kwargs):
                    nonlocal fetch_calls
                    fetch_calls += 1
                    return None, "ERROR: Sign in to confirm you're not a bot"

                with mock.patch("scripts.tagging.review_ui.fetch_yt_description", side_effect=fake_studio_bot_fetch):
                    f_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/fetch-yt",
                        data=json.dumps({"limit": 15}).encode("utf-8"),
                        headers={"Content-Type": "application/json", "X-Studio-Token": token},
                        method="POST",
                    )
                    f_res = json.loads(urllib.request.urlopen(f_req, timeout=5).read().decode("utf-8"))
                self.assertTrue(f_res["rate_limited"])
                self.assertEqual(fetch_calls, 1)
            finally:
                srv.shutdown()
                srv.server_close()


class TestMusicRecognitionAndJointReview(unittest.TestCase):
    def _seed_music_repo(self, root: Path) -> None:
        _seed_temp_repo(root)
        for existing_clip in (root / "_clips").glob("*.md"):
            existing_clip.unlink()
        (root / "_bands").mkdir(exist_ok=True)
        (root / "_songs").mkdir(exist_ok=True)
        (root / "scripts" / "tagging" / "data" / "music_aliases.yml").write_text(
            "schema_version: 1\nsong_aliases: {}\nperformer_aliases: {}\nperformer_kinds: {}\ndisplay_names: {}\n",
            encoding="utf-8",
        )
        (root / "_people" / "ella_fitzgerald.md").write_text(
            "---\nlayout: post\ntitle: Ella Fitzgerald\ncategories:\n- musician\n---\n",
            encoding="utf-8",
        )
        (root / "_songs" / "shiny_stockings.md").write_text(
            "---\nlayout: post\ntitle: Shiny Stockings\nclips: []\n---\n",
            encoding="utf-8",
        )
        (root / "_bands" / "count_basie_orchestra.md").write_text(
            "---\nlayout: post\ntitle: Count Basie Orchestra\nclips: []\n---\n",
            encoding="utf-8",
        )
        (root / "_bands" / "gordon_webster_band.md").write_text(
            "---\nlayout: post\ntitle: Gordon Webster Band\nclips: []\n---\n",
            encoding="utf-8",
        )

    def test_rung1_yt_description_parsing_and_music_aliases_learning(self) -> None:
        from scripts.tagging.topics.music import parse_yt_music_metadata

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)

            # 1. Rung 1 parser handles YouTube "Music in this video" block & explicit lines
            yt_block = (
                "ILHC Finals 2022\n"
                "Music in this video\n"
                "Learn more\n"
                "Listen ad-free with YouTube Premium\n"
                "Song\n"
                "Shiny Stockings\n"
                "Artist\n"
                "Count Basie Orchestra\n"
            )
            parsed = parse_yt_music_metadata(yt_block)
            self.assertTrue(any(d.get("song_title") == "Shiny Stockings" and d.get("performer_name") == "Count Basie Orchestra" for d in parsed))

            multi_yt_block = (
                "Music in this video\n"
                "Song\nShiny Stockings\nArtist\nCount Basie Orchestra\n"
                "Song\nOne O'Clock Jump\nArtist\nGordon Webster Band\n"
            )
            parsed_multi = parse_yt_music_metadata(multi_yt_block)
            self.assertGreaterEqual(len(parsed_multi), 2)

            explicit_desc = "Great showcase! Live music by Gordon Webster Band.\nTune: Shiny Stockings\n"
            parsed_exp = parse_yt_music_metadata(explicit_desc)
            self.assertTrue(any(d.get("song_title") == "Shiny Stockings" for d in parsed_exp))
            self.assertTrue(any(d.get("performer_name") == "Gordon Webster Band" for d in parsed_exp))
            self.assertEqual(parse_yt_music_metadata(""), [])

            # 2. Seed clips -> Rung 1 (`propose --topic music`, `escalate="none"`) plans to iterate through ALL playable clips:
            #    - single-song YT block -> `high_confidence` whole_clip with singular `global.song` & `global.band`
            #    - multi-song YT block -> `needs_escalation` whole_clip preserving `yt_music_hints` for timestamp segmentation
            #    - no-description YouTube clip -> `needs_escalation` queued row (`confidence=0.0`) so every clip is queued!
            #    - Instagram-only clip with no local video -> skipped
            (root / "_clips" / "yt_music_single.md").write_text(
                "---\nlayout: post\ntitle: Basie Showcase\nyoutube_id: YT_DESC_1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "yt_music_multi.md").write_text(
                "---\nlayout: post\ntitle: Two Song Showcase\nyoutube_id: YT_DESC_2\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "no_desc_clip.md").write_text(
                "---\nlayout: post\ntitle: Mystery Clip\nyoutube_id: YT_NODESC\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "ig_no_backup.md").write_text(
                "---\nlayout: post\ntitle: IG Clip\ninstagram_id: DYMwPIgBh1h\ninstagram_type: reel\n---\n",
                encoding="utf-8",
            )
            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            with conn:
                conn.execute(
                    "INSERT INTO yt_metadata (youtube_id, description, duration_sec, channel, chapters_json, fetched_at) VALUES (?, ?, ?, ?, ?, ?)",
                    ("YT_DESC_1", yt_block, 180, "ILHC", "[]", "2026-01-01T00:00:00Z"),
                )
                conn.execute(
                    "INSERT INTO yt_metadata (youtube_id, description, duration_sec, channel, chapters_json, fetched_at) VALUES (?, ?, ?, ?, ?, ?)",
                    ("YT_DESC_2", multi_yt_block, 240, "ILHC", "[]", "2026-01-01T00:00:00Z"),
                )

            ks = load_knowledge_store(root)
            run_proposer_for_topic(conn, ks, topic="music", repo_root=root, escalate="none")

            p_single = conn.execute(
                "SELECT proposal_key, scope_kind, tier, rung_used, proposed_payload_json FROM proposals WHERE clip_id = 'yt_music_single' AND topic = 'music'"
            ).fetchone()
            self.assertIsNotNone(p_single)
            self.assertEqual(p_single["proposal_key"], "yt_music_single:music")
            self.assertEqual(p_single["scope_kind"], "whole_clip")
            self.assertEqual(p_single["tier"], "high_confidence")
            self.assertEqual(p_single["rung_used"], 1)
            pay_single = json.loads(p_single["proposed_payload_json"])
            self.assertEqual(pay_single["global"], {"song": "shiny_stockings", "performers": ["count_basie_orchestra"]})
            self.assertEqual(pay_single["review_status"], {"music": "complete"})

            p_multi = conn.execute(
                "SELECT proposal_key, scope_kind, tier, rung_used, signals_json FROM proposals WHERE clip_id = 'yt_music_multi' AND topic = 'music'"
            ).fetchall()
            self.assertEqual(len(p_multi), 1)
            self.assertEqual(p_multi[0]["proposal_key"], "yt_music_multi:music")
            self.assertEqual(p_multi[0]["tier"], "needs_escalation")
            self.assertEqual(len(json.loads(p_multi[0]["signals_json"])["yt_music_hints"]), 2)

            p_queued = conn.execute(
                "SELECT proposal_key, tier, confidence, signals_json FROM proposals WHERE clip_id = 'no_desc_clip' AND topic = 'music'"
            ).fetchone()
            self.assertIsNotNone(p_queued)
            self.assertEqual(p_queued["proposal_key"], "no_desc_clip:music")
            self.assertEqual(p_queued["tier"], "needs_escalation")
            self.assertEqual(p_queued["confidence"], 0.0)
            self.assertEqual(json.loads(p_queued["signals_json"])["resolution_method"], "queued_for_music_detection")

            self.assertIsNone(
                conn.execute("SELECT 1 FROM proposals WHERE clip_id = 'ig_no_backup' AND topic = 'music'").fetchone()
            )
            conn.close()

            # 3. Deterministic music_aliases.yml learning & lookup under unified `topic="music"`
            data_dir = root / "scripts" / "tagging" / "data"
            s_sum = persist_feedback_learning(
                topic="music",
                action="revised",
                proposed_payload={"global": {"song": "shiny_stocking"}},
                final_payload={
                    "global": {"song": "shiny_stockings", "performers": ["count_basie_orchestra"]},
                    "new_stubs": [
                        {"collection": "songs", "id": "splanky", "title": "Splanky"},
                        {"collection": "bands", "id": "jonathan_stout_campus_five", "title": "Jonathan Stout & His Campus Five"},
                    ],
                },
                raw_name_tokens=["songs:Shiny Stockings (1955 Version)", "performers:Basie Band"],
                data_dir=data_dir,
            )
            self.assertTrue(s_sum["aliases"])
            ks_after = load_knowledge_store(root)
            self.assertEqual(ks_after.resolve_music_alias("songs", "Shiny Stockings (1955 Version)"), "shiny_stockings")
            self.assertEqual(ks_after.resolve_music_alias("songs", "Splanky"), "splanky")
            self.assertEqual(ks_after.resolve_music_alias("performers", "Basie Band"), "count_basie_orchestra")
            self.assertEqual(ks_after.music_display_title("songs", "splanky"), "Splanky")

    def test_rung3_gemini_music_recognition_cases_and_cache_reuse(self) -> None:
        from unittest import mock
        from scripts.tagging.gemini import GeminiValidator

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)

            (root / "_clips" / "clip_joint_ok.md").write_text(
                "---\nlayout: post\ntitle: Basie Finals\nyoutube_id: YT_M1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_uncertain_band.md").write_text(
                "---\nlayout: post\ntitle: Standard Jam\nyoutube_id: YT_M2\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_multi_song.md").write_text(
                "---\nlayout: post\ntitle: Medley Showcase\nyoutube_id: YT_M3\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_interview.md").write_text(
                "---\nlayout: post\ntitle: Frankie Interview\nyoutube_id: YT_M4\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_unclear_music.md").write_text(
                "---\nlayout: post\ntitle: Muffled Band\nyoutube_id: YT_M5\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_trimmed.md").write_text(
                "---\nlayout: post\ntitle: Trimmed Clip\nyoutube_id: YT_M6\nstart_time: '1:00'\nend_time: '2:00'\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "clip_ig_only.md").write_text(
                "---\nlayout: post\ntitle: IG Reel\ninstagram_id: DYMwPIgBh1h\ninstagram_type: reel\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            ks = load_knowledge_store(root)
            gem = GeminiValidator(conn, "test-dummy-key")

            rest_calls: list[dict] = []

            def fake_music_rest(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                p = payload or {}
                rest_calls.append(p)
                vid_uri = ((p.get("input") or [{}])[0]).get("uri", "")
                if "YT_M1" in vid_uri:
                    body = {
                        "has_music": True,
                        "is_multi_song": False,
                        "detections": [
                            {
                                "start_sec": 0,
                                "end_sec": 0,
                                "song_title": "Shiny Stockings",
                                "matched_song_id": "shiny_stockings",
                                "song_confidence": 0.94,
                                "song_alternatives": [],
                                "performers": [
                                    {"name": "Ella Fitzgerald", "kind": "person", "matched_id": "ella_fitzgerald"},
                                    {"name": "Count Basie Orchestra", "kind": "band", "matched_id": "count_basie_orchestra"},
                                ],
                                "performers_confidence": 0.90,
                                "performer_alternatives": [],
                                "performance_type": "recorded",
                                "heard_lyrics_or_mc": "",
                                "arrangement_cue": "Muted trumpet opening + brass shout",
                            }
                        ],
                        "source_url": "",
                        "evidence": "Classic Basie brass arrangement.",
                    }
                    return {
                        "output_text": json.dumps(body),
                        "steps": [
                            {
                                "type": "model_output",
                                "content": [
                                    {
                                        "type": "text",
                                        "text": "{}",
                                        "annotations": [{"url": "https://example.com/basie", "title": "Basie"}],
                                    }
                                ],
                            }
                        ],
                        "usage": {"total_tokens": 300},
                    }
                if "YT_M2" in vid_uri:
                    body = {
                        "has_music": True,
                        "is_multi_song": False,
                        "detections": [
                            {
                                "start_sec": 0,
                                "end_sec": 0,
                                "song_title": "C Jam Blues",
                                "matched_song_id": "",
                                "song_confidence": 0.91,
                                "song_alternatives": ["Duke's Place"],
                                "performers": [
                                    {"name": "Gordon Webster Band", "kind": "band", "matched_id": "gordon_webster_band"},
                                ],
                                "performers_confidence": 0.45,
                                "performer_alternatives": ["Gordon Webster Band", "Jonathan Stout"],
                                "performance_type": "live",
                                "heard_lyrics_or_mc": "MC says C Jam",
                                "arrangement_cue": "Live piano riff",
                            }
                        ],
                        "source_url": "",
                        "evidence": "Song is clear, band is uncertain.",
                    }
                elif "YT_M3" in vid_uri:
                    body = {
                        "has_music": True,
                        "is_multi_song": True,
                        "detections": [
                            {
                                "start_sec": 0,
                                "end_sec": 72,
                                "song_title": "Shiny Stockings",
                                "matched_song_id": "shiny_stockings",
                                "song_confidence": 0.90,
                                "song_alternatives": [],
                                "performers": [
                                    {"name": "Count Basie Orchestra", "kind": "band", "matched_id": "count_basie_orchestra"},
                                ],
                                "performers_confidence": 0.85,
                                "performer_alternatives": [],
                                "performance_type": "recorded",
                                "heard_lyrics_or_mc": "",
                                "arrangement_cue": "Track 1",
                            },
                            {
                                "start_sec": 72,
                                "end_sec": 150,
                                "song_title": "Splanky",
                                "matched_song_id": "",
                                "song_confidence": 0.86,
                                "song_alternatives": [],
                                "performers": [],
                                "performers_confidence": 0.2,
                                "performer_alternatives": [],
                                "performance_type": "recorded",
                                "heard_lyrics_or_mc": "",
                                "arrangement_cue": "Track 2",
                            },
                        ],
                        "source_url": "",
                        "evidence": "Two songs played back to back.",
                    }
                elif "YT_M4" in vid_uri:
                    body = {
                        "has_music": False,
                        "is_multi_song": False,
                        "detections": [],
                        "source_url": "",
                        "evidence": "Spoken interview only, no music.",
                    }
                elif "YT_M5" in vid_uri:
                    body = {
                        "has_music": True,
                        "is_multi_song": False,
                        "detections": [],
                        "source_url": "",
                        "evidence": "Audio too muffled to identify tune.",
                    }
                else:
                    body = {
                        "has_music": True,
                        "is_multi_song": False,
                        "detections": [
                            {
                                "start_sec": 60,
                                "end_sec": 120,
                                "song_title": "Shiny Stockings",
                                "matched_song_id": "shiny_stockings",
                                "song_confidence": 0.88,
                                "song_alternatives": [],
                                "performers": [
                                    {"name": "Count Basie Orchestra", "kind": "band", "matched_id": "count_basie_orchestra"},
                                ],
                                "performers_confidence": 0.82,
                                "performer_alternatives": [],
                                "performance_type": "recorded",
                                "heard_lyrics_or_mc": "",
                                "arrangement_cue": "Trimmed showcase",
                            }
                        ],
                        "source_url": "",
                        "evidence": "Trimmed clip match.",
                    }
                return {"output_text": json.dumps(body), "usage": {"total_tokens": 250}}

            with mock.patch.object(GeminiValidator, "_rest_json", new=fake_music_rest):
                # First seed Rung 1 across all clips, then upgrade in-place via Rung 3 (`--escalate video`)
                run_proposer_for_topic(conn, ks, topic="music", repo_root=root, escalate="none")
                run_proposer_for_topic(conn, ks, topic="music", repo_root=root, escalate="video", gemini=gem)
                calls_after_first = len(rest_calls)
                # 6 YouTube clips called; clip_ig_only skipped with 0 Gemini calls!
                self.assertEqual(calls_after_first, 6)

                # Inspect sent API parameters (model, fps 0.2 + frames+audio, google_search, trimmed offsets)
                m1_payload = next(p for p in rest_calls if "YT_M1" in str(p))
                self.assertEqual(m1_payload["model"], "gemini-4-hydrogen")
                self.assertEqual(m1_payload["input"][0]["processing"], {"type": "static", "fps": 0.2, "content_layers": ["frames", "audio"]})
                self.assertIn({"type": "google_search"}, m1_payload["tools"])

                m6_payload = next(p for p in rest_calls if "YT_M6" in str(p))
                self.assertEqual(m6_payload["input"][0]["processing"].get("start_offset"), "60s")
                self.assertEqual(m6_payload["input"][0]["processing"].get("end_offset"), "120s")

                # Re-running `topic="music"` reuses cached recognize_music_in_video() with ZERO extra REST calls!
                run_proposer_for_topic(conn, ks, topic="music", repo_root=root, escalate="video", gemini=gem)
                self.assertEqual(len(rest_calls), calls_after_first)

            # Every playable clip has exactly ONE unified `{clip_id}:music` proposal row (no fragmented w1/w2 or stale Rung 1 duplicates!)
            all_music_rows = conn.execute("SELECT proposal_key, clip_id FROM proposals WHERE topic = 'music'").fetchall()
            self.assertEqual(len(all_music_rows), 6)

            # Verify Case A: Single-song joint singular `song` + polymorphic `performers` (person + band)
            r1 = conn.execute("SELECT * FROM proposals WHERE proposal_key = 'clip_joint_ok:music'").fetchone()
            self.assertEqual(r1["tier"], "gemini_verified")
            self.assertEqual(r1["scope_kind"], "whole_clip")
            p1 = json.loads(r1["proposed_payload_json"])
            self.assertEqual(p1["global"], {"song": "shiny_stockings", "performers": ["ella_fitzgerald", "count_basie_orchestra"]})
            self.assertEqual(p1["review_status"], {"music": "complete"})
            s1 = json.loads(r1["signals_json"])
            self.assertEqual(s1["source_url"], "https://example.com/basie")
            self.assertEqual(s1["performance_type"], "recorded")

            # Verify Case B: Uncertain performers (<0.65) stay unstaged in performer_candidates while singular `song` is staged
            r2 = conn.execute("SELECT * FROM proposals WHERE proposal_key = 'clip_uncertain_band:music'").fetchone()
            self.assertEqual(r2["tier"], "gemini_verified")
            p2 = json.loads(r2["proposed_payload_json"])
            self.assertEqual(p2["global"], {"song": "c_jam_blues"})
            self.assertNotIn("performers", p2["global"])
            self.assertEqual(p2["review_status"], {"music": "complete"})
            s2 = json.loads(r2["signals_json"])
            self.assertTrue(any(c.get("id") == "gordon_webster_band" for c in (s2.get("performer_candidates") or [])))

            # Verify Case C: Multi-song emits ONE `multi_segment` proposal per clip holding ALL `(start_time, end_time, song, performers)` segments
            r3 = conn.execute("SELECT * FROM proposals WHERE proposal_key = 'clip_multi_song:music'").fetchone()
            self.assertIsNotNone(r3)
            self.assertEqual(r3["scope_kind"], "multi_segment")
            self.assertEqual((r3["window_start_sec"], r3["window_end_sec"]), (0.0, 72.0))
            p3 = json.loads(r3["proposed_payload_json"])
            self.assertEqual(len(p3["segments"]), 2)
            self.assertEqual(p3["segments"][0]["song"], "shiny_stockings")
            self.assertEqual(p3["segments"][0]["performers"], ["count_basie_orchestra"])
            self.assertEqual(p3["segments"][1]["song"], "splanky")
            self.assertNotIn("performers", p3["segments"][1])
            self.assertEqual(p3["review_status"], {"music": "complete"})

            # Verify Case D: has_music=False -> verify_empty marking `review_status.music: complete`
            r4 = conn.execute("SELECT * FROM proposals WHERE proposal_key = 'clip_interview:music'").fetchone()
            self.assertEqual(r4["scope_kind"], "verify_empty")
            self.assertEqual(r4["tier"], "gemini_verified")
            self.assertEqual(json.loads(r4["proposed_payload_json"])["review_status"], {"music": "complete"})

            # Verify Case E: has_music=True with empty detections -> needs_escalation preserving evidence
            r5 = conn.execute("SELECT * FROM proposals WHERE proposal_key = 'clip_unclear_music:music'").fetchone()
            self.assertEqual(r5["tier"], "needs_escalation")
            self.assertIn("muffled", json.loads(r5["signals_json"]).get("evidence", "").lower())

            # Verify Case F: IG-only clip skipped cleanly
            self.assertIsNone(conn.execute("SELECT 1 FROM proposals WHERE clip_id = 'clip_ig_only' AND topic = 'music'").fetchone())
            conn.close()

    def test_joint_review_studio_live_fuzzy_dedup_edits_and_apply_end_to_end(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)

            (root / "_clips" / "music_clip_a.md").write_text(
                "---\nlayout: post\ntitle: Clip A\nyoutube_id: YT_A1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "music_clip_b.md").write_text(
                "---\nlayout: post\ntitle: Clip B\nyoutube_id: YT_B1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "music_clip_c.md").write_text(
                "---\nlayout: post\ntitle: Clip C\nyoutube_id: YT_C1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "music_clip_multi.md").write_text(
                "---\nlayout: post\ntitle: Clip Multi\nyoutube_id: YT_M9\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            (root / "_clips" / "music_clip_d_interview.md").write_text(
                "---\nlayout: post\ntitle: Clip D Interview\nyoutube_id: YT_D1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            with conn:
                # Clip A: proposes brand-new song & brand-new band sharing identical slug `blue_skies` (tests zero song/performer slug collision!)
                upsert_proposal(
                    conn,
                    proposal_key="music_clip_a:music",
                    clip_id="music_clip_a",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="gemini_verified",
                    rung_used=3,
                    confidence=0.92,
                    proposed_payload={
                        "global": {"song": "blue_skies", "performers": ["blue_skies"]},
                        "new_stubs": [
                            {"collection": "songs", "id": "blue_skies", "title": "Blue Skies"},
                            {"collection": "bands", "id": "blue_skies", "title": "Blue Skies"},
                        ],
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video", "song_confidence": 0.92, "performers_confidence": 0.85},
                )
                # Clip B: near-duplicate of queued song `blue_skies` ("Blue Skie") and catalog band `count_basie_orchestra` ("Count Basie Orchestras")
                #         plus cross-collection fuzzy match against catalog person `ella_fitzgerald` ("Ella Fitzgeralds")!
                upsert_proposal(
                    conn,
                    proposal_key="music_clip_b:music",
                    clip_id="music_clip_b",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="needs_escalation",
                    rung_used=3,
                    confidence=0.72,
                    proposed_payload={
                        "global": {"song": "blue_skie", "performers": ["count_basie_orchestras", "ella_fitzgeralds"]},
                        "new_stubs": [
                            {"collection": "songs", "id": "blue_skie", "title": "Blue Skie"},
                            {"collection": "bands", "id": "count_basie_orchestras", "title": "Count Basie Orchestras"},
                            {"collection": "bands", "id": "ella_fitzgeralds", "title": "Ella Fitzgeralds"},
                        ],
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video", "song_confidence": 0.72, "performers_confidence": 0.70},
                )
                # Clip C: music row for testing `band_members` + `performer_kinds` toggle alongside singular `song` + `performers`
                upsert_proposal(
                    conn,
                    proposal_key="music_clip_c:music",
                    clip_id="music_clip_c",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="needs_escalation",
                    rung_used=3,
                    confidence=0.75,
                    proposed_payload={
                        "global": {"song": "shiny_stockings", "performers": ["campus_five"]},
                        "new_stubs": [{"collection": "bands", "id": "campus_five", "title": "Campus Five"}],
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video", "performers_confidence": 0.75},
                )
                # Clip Multi: ONE `multi_segment` card per clip holding multiple `(start_time, end_time, song, performers)` segments
                upsert_proposal(
                    conn,
                    proposal_key="music_clip_multi:music",
                    clip_id="music_clip_multi",
                    topic="music",
                    scope_kind="multi_segment",
                    tier="needs_escalation",
                    rung_used=3,
                    confidence=0.82,
                    window_start_sec=0.0,
                    window_end_sec=60.0,
                    proposed_payload={
                        "segments": [
                            {
                                "id": "shiny_stockings_1",
                                "start_time": "0:00",
                                "end_time": "1:00",
                                "song": "shiny_stockings",
                                "performers": ["count_basie_orchestra"],
                            },
                            {
                                "id": "jump_2",
                                "start_time": "1:00",
                                "end_time": "2:00",
                                "song": "one_oclock_jump",
                                "performers": ["gordon_webster_band", "ella_fitzgerald"],
                            },
                        ],
                        "new_stubs": [{"collection": "songs", "id": "one_oclock_jump", "title": "One O'Clock Jump"}],
                        "review_status": {"music": "complete"},
                    },
                    signals={"is_multi_song": True},
                )
            conn.close()

            class MusicStudioHandler(StudioHandler):
                pass

            MusicStudioHandler.db_path = db_path
            MusicStudioHandler.repo_root = root
            MusicStudioHandler.auth_token = None

            srv = ThreadingHTTPServer(("127.0.0.1", 0), MusicStudioHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            def get_json(path: str) -> dict:
                return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read().decode("utf-8"))

            try:
                # 1. HTML datalists & /api/init expose unified `music` topic + `songs`, `bands`, `people` catalogs
                studio_html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
                for dl_id in ("dlSongsCatalog", "dlBandsCatalog", "dlPerformersCatalog", "dlPeopleCatalog"):
                    self.assertIn(dl_id, studio_html)
                init_obj = get_json("/api/init")
                self.assertIn("music", init_obj["topics_meta"])
                self.assertNotIn("songs", init_obj["topics_meta"])
                self.assertNotIn("bands", init_obj["topics_meta"])
                self.assertIn("songs", init_obj["catalog_by_topic"])
                self.assertIn("bands", init_obj["catalog_by_topic"])

                # 2. Approve Clip A (`blue_skies` song + `blue_skies` band) -> queued_stubs_by_col tracks both without collision,
                #    and Clip B receives live fuzzy duplicate warnings for BOTH `songs` (queued) and `bands` (catalog)!
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": "music_clip_a:music",
                        "clip_id": "music_clip_a",
                        "topic": "music",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )
                pending_music = get_json("/api/items?topic=music&view=pending")
                q_by_col = pending_music.get("queued_stubs_by_col") or {}
                self.assertIn("blue_skies", q_by_col.get("songs", {}))
                self.assertIn("blue_skies", q_by_col.get("bands", {}))

                clip_b = next(x for x in pending_music["items"] if x["clip_id"] == "music_clip_b")
                b_warns = clip_b["signals"].get("typo_warnings") or []
                self.assertTrue(
                    any(w.get("collection") == "songs" and w["close_slug"] == "blue_skies" and w.get("close_source") == "queued" for w in b_warns),
                    f"Expected queued songs close match in {b_warns}",
                )
                self.assertTrue(
                    any(w.get("collection") == "bands" and w["close_slug"] == "count_basie_orchestra" for w in b_warns),
                    f"Expected catalog bands close match in {b_warns}",
                )
                self.assertTrue(
                    any(
                        w.get("collection") == "bands"
                        and w.get("close_collection") == "people"
                        and w["close_slug"] == "ella_fitzgerald"
                        for w in b_warns
                    ),
                    f"Expected cross-collection people close match in {b_warns}",
                )

                # 3. Unified `/api/edit` on Clip B: stage draft (`approve_now=False`), test `clear_performers=True`,
                #    then re-stage singular `song` + polymorphic `performers` (`band` + existing `person`) and accept
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "music_clip_b:music",
                        "clip_id": "music_clip_b",
                        "topic": "music",
                        "mode": "whole_clip",
                        "song": "Blue Skies",
                        "performers": ["Count Basie Orchestra", "Ella Fitzgerald"],
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                pending_b1 = next(
                    x for x in get_json("/api/items?topic=music&view=pending")["items"] if x["clip_id"] == "music_clip_b"
                )
                self.assertEqual(
                    pending_b1["effective_payload"]["global"],
                    {"song": "blue_skies", "performers": ["count_basie_orchestra", "ella_fitzgerald"]},
                )
                self.assertEqual(pending_b1["effective_payload"]["review_status"], {"music": "complete"})

                # Clear performers while keeping song -> sets `performers: None`
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "music_clip_b:music",
                        "clip_id": "music_clip_b",
                        "topic": "music",
                        "mode": "whole_clip",
                        "song": "Blue Skies",
                        "performers": [],
                        "clear_performers": True,
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                pending_b2 = next(
                    x for x in get_json("/api/items?topic=music&view=pending")["items"] if x["clip_id"] == "music_clip_b"
                )
                self.assertEqual(pending_b2["effective_payload"]["global"], {"song": "blue_skies", "performers": None})
                self.assertEqual(pending_b2["effective_payload"]["review_status"], {"music": "complete"})

                # Re-stage joint Song + Performers (band + existing musician person) and accept via `/api/decide`
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "music_clip_b:music",
                        "clip_id": "music_clip_b",
                        "topic": "music",
                        "mode": "whole_clip",
                        "song": "Blue Skies",
                        "performers": ["Count Basie Orchestra", "Ella Fitzgerald"],
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": "music_clip_b:music",
                        "clip_id": "music_clip_b",
                        "topic": "music",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )

                # 4. `/api/edit` on Clip C (`topic="music"`) with `performer_kinds` override + `band_members`
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "music_clip_c:music",
                        "clip_id": "music_clip_c",
                        "topic": "music",
                        "mode": "whole_clip",
                        "song": "Shiny Stockings",
                        "performers": ["Campus Five", "Louis Armstrong"],
                        "performer_kinds": {"campus_five": "bands", "louis_armstrong": "people"},
                        "band_members": ["Jonathan Stout"],
                        "review_status": "complete",
                        "approve_now": True,
                    },
                )

                # 5. `/api/edit` in `multi_segment` mode edits all song+performers segments on one card together,
                #    and `verify_empty` on `music_clip_d_interview` sets `review_status.music: complete`
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "music_clip_multi:music",
                        "clip_id": "music_clip_multi",
                        "topic": "music",
                        "mode": "multi_segment",
                        "segments": [
                            {
                                "id": "shiny_stockings_1",
                                "start_time": "0:05",
                                "end_time": "1:02",
                                "song": "shiny_stockings",
                                "performers": ["count_basie_orchestra"],
                            },
                            {
                                "id": "jump_2",
                                "start_time": "1:02",
                                "end_time": "2:05",
                                "song": "One O'Clock Jump",
                                "performers": ["gordon_webster_band", "Ella Fitzgerald"],
                            },
                        ],
                        "review_status": "complete",
                        "approve_now": True,
                    },
                )
                post_json(
                    "/api/edit",
                    {
                        "clip_id": "music_clip_d_interview",
                        "topic": "music",
                        "mode": "verify_empty",
                        "review_status": "complete",
                        "approve_now": True,
                    },
                )

                # Verify multi_segment SQLite first-segment bounds updated accurately
                chk_conn = open_workspace_db(db_path)
                m_row = chk_conn.execute(
                    "SELECT scope_kind, window_start_sec, window_end_sec FROM proposals WHERE proposal_key = 'music_clip_multi:music'"
                ).fetchone()
                chk_conn.close()
                self.assertEqual((m_row["scope_kind"], m_row["window_start_sec"], m_row["window_end_sec"]), ("multi_segment", 5.0, 62.0))

                # 6. Apply all approved proposals (dry_run=True first, then real /api/apply)
                dry_conn = open_workspace_db(db_path)
                dry_res = apply_approved_proposals(dry_conn, repo_root=root, dry_run=True)
                dry_conn.close()
                self.assertEqual(dry_res["errors"], [])
                self.assertFalse((root / "_songs" / "blue_skies.md").exists())

                apply_res = post_json("/api/apply", {})
                self.assertEqual(apply_res["errors"], [])
            finally:
                srv.shutdown()
                srv.server_close()

            # Verify frontmatter-only stubs (`body == ""`) and singular clip/segment frontmatter
            song_fm, song_body = load_frontmatter(root / "_songs" / "blue_skies.md")
            self.assertEqual((song_fm["title"], song_body), ("Blue Skies", ""))

            band_fm, band_body = load_frontmatter(root / "_bands" / "blue_skies.md")
            self.assertEqual((band_fm["title"], band_body), ("Blue Skies", ""))

            campus_fm, campus_body = load_frontmatter(root / "_bands" / "campus_five.md")
            self.assertEqual(campus_fm["people"], ["jonathan_stout"])
            self.assertEqual(campus_body, "")

            js_fm, js_body = load_frontmatter(root / "_people" / "jonathan_stout.md")
            self.assertEqual(js_fm["categories"], ["musician"])
            self.assertEqual(js_body, "")

            la_fm, la_body = load_frontmatter(root / "_people" / "louis_armstrong.md")
            self.assertEqual(la_fm["categories"], ["musician"])
            self.assertEqual(la_body, "")
            self.assertFalse((root / "_bands" / "louis_armstrong.md").exists())
            self.assertFalse((root / "_bands" / "ella_fitzgerald.md").exists())

            fm_b, _ = load_frontmatter(root / "_clips" / "music_clip_b.md")
            self.assertEqual(fm_b["song"], "blue_skies")
            self.assertEqual(fm_b["performers"], ["count_basie_orchestra", "ella_fitzgerald"])
            self.assertEqual(fm_b["review_status"], {"music": "complete"})

            fm_c, _ = load_frontmatter(root / "_clips" / "music_clip_c.md")
            self.assertEqual(fm_c["song"], "shiny_stockings")
            self.assertEqual(fm_c["performers"], ["campus_five", "louis_armstrong"])
            self.assertEqual(fm_c["review_status"], {"music": "complete"})

            fm_d, _ = load_frontmatter(root / "_clips" / "music_clip_d_interview.md")
            self.assertNotIn("song", fm_d)
            self.assertNotIn("performers", fm_d)
            self.assertEqual(fm_d["review_status"], {"music": "complete"})

            fm_multi, _ = load_frontmatter(root / "_clips" / "music_clip_multi.md")
            self.assertNotIn("song", fm_multi)
            self.assertNotIn("performers", fm_multi)
            self.assertEqual(len(fm_multi["segments"]), 2)
            self.assertEqual(fm_multi["segments"][0]["song"], "shiny_stockings")
            self.assertEqual(fm_multi["segments"][0]["performers"], ["count_basie_orchestra"])
            self.assertEqual(fm_multi["segments"][1]["song"], "one_oclock_jump")
            self.assertEqual(fm_multi["segments"][1]["performers"], ["gordon_webster_band", "ella_fitzgerald"])
            self.assertEqual(fm_multi["review_status"], {"music": "complete"})

            ps_mod = load_parse_submission_module(root)
            self.assertEqual(ps_mod.validate_all_clips(root), [])
            self.assertEqual(ps_mod.validate_all_bands(root), [])

    def test_unrevised_music_proposal_partial_decision_and_batch_auto_seeding(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import time
        from unittest import mock
        import urllib.request
        from scripts.tagging.gemini import GeminiValidator
        from scripts.tagging.review_ui import EscalationJobManager, StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)
            (root / "_clips" / "partial_joint_clip.md").write_text(
                "---\nlayout: post\ntitle: Partial Joint Clip\nyoutube_id: YT_PART1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "unseeded_batch_clip.md").write_text(
                "---\nlayout: post\ntitle: Unseeded Batch Clip\nyoutube_id: YT_BATCH1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            with conn:
                upsert_proposal(
                    conn,
                    proposal_key="partial_joint_clip:music",
                    clip_id="partial_joint_clip",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="gemini_verified",
                    rung_used=3,
                    confidence=0.90,
                    proposed_payload={
                        "global": {"song": "shiny_stockings", "performers": ["count_basie_orchestra"]},
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video"},
                )
            conn.close()

            def fake_batch_music_rest(
                self_gem: GeminiValidator, method: str, url: str, payload: dict | None = None, timeout: int = 180
            ) -> dict:
                return {
                    "output_text": json.dumps(
                        {
                            "has_music": True,
                            "is_multi_song": False,
                            "detections": [
                                {
                                    "start_sec": 0,
                                    "end_sec": 0,
                                    "song_title": "Shiny Stockings",
                                    "matched_song_id": "shiny_stockings",
                                    "song_confidence": 0.93,
                                    "song_alternatives": [],
                                    "performers": [
                                        {"name": "Gordon Webster Band", "kind": "band", "matched_id": "gordon_webster_band"},
                                    ],
                                    "performers_confidence": 0.89,
                                    "performer_alternatives": [],
                                    "performance_type": "live",
                                    "heard_lyrics_or_mc": "",
                                    "arrangement_cue": "Live horns",
                                }
                            ],
                            "source_url": "",
                            "evidence": "Live band performance",
                        }
                    ),
                    "usage": {"total_tokens": 210},
                }

            class PartialTestHandler(StudioHandler):
                pass

            PartialTestHandler.db_path = db_path
            PartialTestHandler.repo_root = root
            PartialTestHandler.auth_token = None
            PartialTestHandler.job_manager = EscalationJobManager(db_path, root, max_workers=1)

            srv = ThreadingHTTPServer(("127.0.0.1", 0), PartialTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()
            try:
                # 1. Accepting an unrevised `music` proposal as `partial` rewrites `review_status.music` to `partial`
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/decide",
                    data=json.dumps(
                        {
                            "proposal_key": "partial_joint_clip:music",
                            "clip_id": "partial_joint_clip",
                            "topic": "music",
                            "decision": "accepted",
                            "review_status": "partial",
                        }
                    ).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                resp = json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))
                self.assertTrue(resp["ok"])

                # 2. Clicking `✨ Video (+15)` for `topic="music"` auto-seeds Rung-1 proposals for unseeded clips and escalates them!
                with mock.patch.object(GeminiValidator, "_rest_json", new=fake_batch_music_rest):
                    q_req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/queue-escalations",
                        data=json.dumps({"topic": "music", "mode": "video", "limit": 15, "api_key": "dummy-key"}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    q_res = json.loads(urllib.request.urlopen(q_req, timeout=5).read().decode("utf-8"))
                    self.assertEqual(q_res["queued_clip_ids"], ["unseeded_batch_clip"])
                    deadline = time.time() + 5.0
                    while time.time() < deadline:
                        snap = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/api/jobs", timeout=5).read().decode("utf-8"))
                        if snap["summary"]["in_process_total"] == 0 and snap["summary"]["completed"] == 1:
                            break
                        time.sleep(0.05)
            finally:
                if PartialTestHandler.job_manager is not None:
                    PartialTestHandler.job_manager.shutdown()
                srv.shutdown()
                srv.server_close()

            apply_conn = open_workspace_db(db_path)
            upgraded_row = apply_conn.execute(
                "SELECT tier, rung_used, proposed_payload_json FROM proposals WHERE proposal_key = 'unseeded_batch_clip:music'"
            ).fetchone()
            self.assertEqual((upgraded_row["tier"], upgraded_row["rung_used"]), ("gemini_verified", 3))
            self.assertEqual(
                json.loads(upgraded_row["proposed_payload_json"])["global"],
                {"song": "shiny_stockings", "performers": ["gordon_webster_band"]},
            )
            apply_res = apply_approved_proposals(apply_conn, repo_root=root, dry_run=False)
            apply_conn.close()
            self.assertEqual(apply_res["errors"], [])

            fm, _ = load_frontmatter(root / "_clips" / "partial_joint_clip.md")
            self.assertEqual(fm["song"], "shiny_stockings")
            self.assertEqual(fm["performers"], ["count_basie_orchestra"])
            self.assertEqual(fm["review_status"], {"music": "partial"})

    def test_legacy_band_proposal_migration_and_multiline_autocomplete_ui(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import STUDIO_HTML, StudioHandler
        from scripts.tagging.topics.music import _split_performer_credit

        # Safe duet vs ensemble splitting
        self.assertEqual(
            [p["name"] for p in _split_performer_credit("Harlem Blues and Jazz Band")],
            ["Harlem Blues and Jazz Band"],
        )
        self.assertEqual(
            [p["name"] for p in _split_performer_credit("Wycliffe Gordon & Ronald Westray")],
            ["Wycliffe Gordon", "Ronald Westray"],
        )
        self.assertEqual(
            [p["name"] for p in _split_performer_credit("Ivie Anderson & The Crinoline Choir")],
            ["Ivie Anderson", "The Crinoline Choir"],
        )

        # UI exposes multi-line Tab-completing stack and drops comma-separated input prompts
        self.assertIn("function createAutocompleteInputStack", STUDIO_HTML)
        self.assertIn("function extractPerformersList", STUDIO_HTML)
        self.assertIn("function splitPerformerAltChip", STUDIO_HTML)
        self.assertNotIn("comma-separated people or bands", STUDIO_HTML)
        self.assertNotIn("musicians, comma-separated", STUDIO_HTML)
        self.assertNotIn("Performers (comma-sep)", STUDIO_HTML)
        self.assertNotIn("tag(s), comma-separated", STUDIO_HTML)
        self.assertNotIn("Band Members", STUDIO_HTML)
        self.assertNotIn("edBandMembersHost", STUDIO_HTML)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)
            (root / "_clips" / "legacy_soloist_clip.md").write_text(
                "---\nlayout: post\ntitle: Legacy Soloist Clip\nyoutube_id: YT_LEG1\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "legacy_comma_name_clip.md").write_text(
                "---\nlayout: post\ntitle: Legacy Comma Performer Clip\nyoutube_id: YT_LEG2\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "legacy_clear_perf_clip.md").write_text(
                "---\nlayout: post\ntitle: Legacy Explicit Clear Clip\nyoutube_id: YT_LEG3\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            with conn:
                # 1. Pre-refactor row with legacy global.band + stale bands stub for existing _people/ella_fitzgerald.md
                #    + accidental draft missing `performers` (mimicking the UI bug on 3_moe_vincenzo)
                upsert_proposal(
                    conn,
                    proposal_key="legacy_soloist_clip:music",
                    clip_id="legacy_soloist_clip",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="gemini_verified",
                    rung_used=3,
                    confidence=0.95,
                    proposed_payload={
                        "global": {"song": "shiny_stockings", "band": "ella_fitzgerald"},
                        "new_stubs": [
                            {"collection": "bands", "id": "ella_fitzgerald", "title": "Ella Fitzgerald"},
                        ],
                        "review_status": {"music": "complete"},
                    },
                    signals={
                        "resolution_method": "gemini_music_video",
                        "band_confidence": 0.96,
                        "band_alternatives": ["Wycliffe Gordon & Ronald Westray"],
                        "band_candidates": [
                            {"id": "harlem_blues_and_jazz_band", "title": "Harlem Blues and Jazz Band", "confidence": 0.0, "in_catalog": False},
                        ],
                        "raw_name_tokens": ["songs:Shiny Stockings", "bands:Ella Fitzgerald"],
                    },
                )
                conn.execute(
                    "UPDATE proposals SET revised_payload_json = ? WHERE proposal_key = ?",
                    (
                        json.dumps({"review_status": {"music": "complete"}, "global": {"song": "shiny_stockings"}}),
                        "legacy_soloist_clip:music",
                    ),
                )
                # 2. Row where user explicitly cleared performers (`performers: None`) — must NOT be wiped
                upsert_proposal(
                    conn,
                    proposal_key="legacy_clear_perf_clip:music",
                    clip_id="legacy_clear_perf_clip",
                    topic="music",
                    scope_kind="whole_clip",
                    tier="gemini_verified",
                    rung_used=3,
                    confidence=0.9,
                    proposed_payload={
                        "global": {"song": "shiny_stockings", "band": "ella_fitzgerald"},
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video"},
                )
                conn.execute(
                    "UPDATE proposals SET revised_payload_json = ? WHERE proposal_key = ?",
                    (
                        json.dumps({"review_status": {"music": "complete"}, "global": {"song": "shiny_stockings", "performers": None}}),
                        "legacy_clear_perf_clip:music",
                    ),
                )
            sync_workspace(conn, root)
            conn.close()

            class LegacyTestHandler(StudioHandler):
                pass

            LegacyTestHandler.db_path = db_path
            LegacyTestHandler.repo_root = root
            LegacyTestHandler.auth_token = None

            srv = ThreadingHTTPServer(("127.0.0.1", 0), LegacyTestHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            def get_json(path: str) -> dict:
                return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read().decode("utf-8"))

            try:
                init_obj = get_json("/api/init")
                ella_entry = next(x for x in init_obj["catalog_by_topic"]["people"] if x["id"] == "ella_fitzgerald")
                self.assertIn("musician", ella_entry.get("categories", []))
                self.assertIn("historical_figure", ella_entry)

                pending = get_json("/api/items?topic=music&view=pending")["items"]
                leg_item = next(x for x in pending if x["clip_id"] == "legacy_soloist_clip")
                self.assertFalse(leg_item["has_draft_edits"])
                self.assertEqual(leg_item["effective_payload"]["global"], {"song": "shiny_stockings", "performers": ["ella_fitzgerald"]})
                self.assertNotIn("new_stubs", leg_item["effective_payload"])
                self.assertEqual(leg_item["signals"]["performers_confidence"], 0.96)
                self.assertNotIn("band_confidence", leg_item["signals"])
                self.assertEqual(leg_item["signals"]["performer_alternatives"], ["Wycliffe Gordon & Ronald Westray"])
                self.assertEqual(leg_item["signals"]["performer_candidates"][0]["collection"], "bands")
                self.assertEqual(leg_item["signals"]["raw_name_tokens"], ["songs:Shiny Stockings", "performers:Ella Fitzgerald"])

                clr_item = next(x for x in pending if x["clip_id"] == "legacy_clear_perf_clip")
                self.assertTrue(clr_item["has_draft_edits"])
                self.assertIsNone(clr_item["effective_payload"]["global"]["performers"])

                # Accepting the migrated row applies cleanly without creating _bands/ella_fitzgerald.md
                post_json(
                    "/api/decide",
                    {
                        "proposal_key": "legacy_soloist_clip:music",
                        "clip_id": "legacy_soloist_clip",
                        "topic": "music",
                        "decision": "accepted",
                        "review_status": "complete",
                    },
                )
                # Multi-line list input containing a comma in a single performer name is NOT split on comma
                post_json(
                    "/api/edit",
                    {
                        "clip_id": "legacy_comma_name_clip",
                        "topic": "music",
                        "mode": "whole_clip",
                        "song": "Shiny Stockings",
                        "performers": ["Smith, Jr. Trio"],
                        "review_status": "complete",
                        "approve_now": True,
                    },
                )
                apply_res = post_json("/api/apply", {})
                self.assertEqual(apply_res["errors"], [])
            finally:
                srv.shutdown()
                srv.server_close()

            self.assertFalse((root / "_bands" / "ella_fitzgerald.md").exists())
            fm_leg, _ = load_frontmatter(root / "_clips" / "legacy_soloist_clip.md")
            self.assertEqual(fm_leg["song"], "shiny_stockings")
            self.assertEqual(fm_leg["performers"], ["ella_fitzgerald"])

            fm_comma, _ = load_frontmatter(root / "_clips" / "legacy_comma_name_clip.md")
            self.assertEqual(fm_comma["performers"], ["smith_jr_trio"])
            band_fm, _ = load_frontmatter(root / "_bands" / "smith_jr_trio.md")
            self.assertEqual(band_fm["title"], "Smith, Jr. Trio")

            ps_mod = load_parse_submission_module(root)
            self.assertEqual(ps_mod.validate_all_clips(root), [])
            self.assertEqual(ps_mod.validate_all_bands(root), [])

    def test_review_studio_js_runtime_music_manual_entry_dropdown_and_segments_in_gjs(self) -> None:
        import re
        import shutil
        import subprocess
        from scripts.tagging.review_ui import STUDIO_HTML

        js_bin = shutil.which("node") or shutil.which("nodejs") or shutil.which("gjs")
        if not js_bin:
            self.skipTest("Neither node nor gjs runtime available")

        m = re.findall(r"<script>(.*?)</script>", STUDIO_HTML, re.S)
        self.assertEqual(len(m), 1)
        studio_js = m[0].rsplit("init();", 1)[0]
        dom_ids = sorted(set(re.findall(r'id="([^"]+)"', STUDIO_HTML)))

        harness = (
            f"const DOM_IDS = {json.dumps(dom_ids)};\n"
            + r"""
const byId = {};
const posted = [];
const timeouts = [];

function matchesSel(el, sel) {
  if (!el || !sel) return false;
  if (sel.startsWith("#")) return el.id === sel.slice(1);
  if (sel.startsWith(".")) return el.classList.contains(sel.slice(1));
  return el.tagName === sel.toUpperCase();
}

function walkAll(root, sel, out) {
  if (!root || !root.children) return out;
  for (const ch of root.children) {
    if (matchesSel(ch, sel)) out.push(ch);
    walkAll(ch, sel, out);
  }
  return out;
}

function makeEl(tag, initId) {
  let _id = initId || "";
  let _clsSet = new Set();
  let _inner = "";
  const _listeners = {};
  const el = {
    tagName: String(tag || "DIV").toUpperCase(),
    get id() { return _id; },
    set id(v) { _id = String(v || ""); if (_id) byId[_id] = this; },
    get className() { return Array.from(_clsSet).join(" "); },
    set className(v) {
      _clsSet = new Set(String(v || "").split(/\s+/).filter(Boolean));
    },
    value: "",
    textContent: "",
    placeholder: "",
    type: "text",
    tabIndex: 0,
    hidden: false,
    checked: false,
    disabled: false,
    style: {},
    dataset: {},
    parentNode: null,
    children: [],
    classList: {
      add: (...xs) => xs.forEach(x => { if (x) _clsSet.add(x); }),
      remove: (...xs) => xs.forEach(x => _clsSet.delete(x)),
      contains: x => _clsSet.has(x),
      toggle: (x, force) => {
        const next = force !== undefined ? Boolean(force) : !_clsSet.has(x);
        if (next) _clsSet.add(x); else _clsSet.delete(x);
        return next;
      }
    },
    appendChild(ch) {
      if (ch.parentNode) {
        const idx = ch.parentNode.children.indexOf(ch);
        if (idx >= 0) ch.parentNode.children.splice(idx, 1);
      }
      ch.parentNode = this;
      this.children.push(ch);
      return ch;
    },
    insertBefore(ch, ref) {
      if (!ref) return this.appendChild(ch);
      if (ch.parentNode) {
        const oldIdx = ch.parentNode.children.indexOf(ch);
        if (oldIdx >= 0) ch.parentNode.children.splice(oldIdx, 1);
      }
      const rIdx = this.children.indexOf(ref);
      ch.parentNode = this;
      if (rIdx >= 0) this.children.splice(rIdx, 0, ch);
      else this.children.push(ch);
      return ch;
    },
    remove() {
      if (this.parentNode) {
        const idx = this.parentNode.children.indexOf(this);
        if (idx >= 0) this.parentNode.children.splice(idx, 1);
        this.parentNode = null;
      }
    },
    contains(other) {
      let cur = other;
      while (cur) {
        if (cur === this) return true;
        cur = cur.parentNode;
      }
      return false;
    },
    closest(sel) {
      let cur = this;
      while (cur) {
        if (matchesSel(cur, sel)) return cur;
        cur = cur.parentNode;
      }
      return null;
    },
    focus() { document.activeElement = this; this.dispatchEvent({ type: "focus", preventDefault() {}, stopPropagation() {} }); },
    scrollIntoView() {},
    setAttribute() {},
    addEventListener(ev, fn) { (_listeners[ev] = _listeners[ev] || []).push(fn); },
    dispatchEvent(evObj) {
      const e = evObj || { type: "", preventDefault() {}, stopPropagation() {} };
      if (!e.preventDefault) e.preventDefault = () => { e.defaultPrevented = true; };
      if (!e.stopPropagation) e.stopPropagation = () => {};
      (_listeners[e.type] || []).forEach(fn => fn.call(this, e));
      return e;
    },
    querySelector(sel) {
      const hits = walkAll(this, sel, []);
      return hits.length ? hits[0] : null;
    },
    querySelectorAll(sel) {
      return walkAll(this, sel, []);
    },
    click() {
      const ev = { type: "click", preventDefault() {}, stopPropagation() {} };
      if (typeof this.onclick === "function") this.onclick(ev);
      this.dispatchEvent(ev);
    },
    get innerHTML() { return _inner; },
    set innerHTML(html) {
      _inner = String(html || "");
      this.children = [];
      const tagRe = /<(input|button|span|div|label|select|strong)\b([^>]*)>/gi;
      let tm;
      while ((tm = tagRe.exec(_inner)) !== null) {
        const tagName = tm[1];
        const attrs = tm[2] || "";
        const idM = attrs.match(/\bid="([^"]+)"/i);
        const clsM = attrs.match(/\bclass="([^"]+)"/i);
        const valM = attrs.match(/\bvalue="([^"]*)"/i);
        const ch = makeEl(tagName, idM ? idM[1] : "");
        if (clsM) ch.className = clsM[1];
        if (valM) ch.value = valM[1];
        if (/\bhidden\b/i.test(attrs)) ch.hidden = true;
        if (/\bchecked\b/i.test(attrs)) ch.checked = true;
        this.appendChild(ch);
      }
    }
  };
  if (_id) byId[_id] = el;
  return el;
}

DOM_IDS.forEach(id => makeEl("DIV", id));
globalThis.window = { location: { origin: "http://127.0.0.1:8765" } };
globalThis.document = {
  activeElement: null,
  getElementById: id => byId[id] || null,
  createElement: t => makeEl(t),
  querySelectorAll: sel => walkAll(byId["rowsList"], sel, []),
  addEventListener: () => {}
};
globalThis.setTimeout = (fn) => { timeouts.push(fn); return timeouts.length; };
globalThis.clearTimeout = () => {};
globalThis.setInterval = () => 1;
globalThis.clearInterval = () => {};
globalThis.URLSearchParams = class { constructor() {} toString() { return ""; } };
globalThis.fetch = (url, opts) => {
  if (opts && opts.method === "POST") {
    posted.push({ url, body: JSON.parse(opts.body || "{}") });
  }
  return Promise.resolve({
    ok: true,
    status: 200,
    json: () => Promise.resolve({
      ok: true,
      items: state.items,
      counts: {},
      queued_stubs: {},
      queued_stubs_by_col: {},
      approved_unapplied_total: 0,
      jobs_snapshot: { summary: { running: 0, queued: 0, in_process_total: 0, completed: 0, errors: 0, completed_seq: 0 }, active_by_clip: {} }
    })
  });
};
function assert(cond, msg) {
  if (!cond) throw new Error("ASSERT FAILED: " + msg);
}
function flushTimeouts() {
  while (timeouts.length) {
    const fn = timeouts.shift();
    fn();
  }
}
"""
            + studio_js
            + r"""
state.topicsMeta = {
  music: { emoji: "🎵", label: "Music", default_mode: "whole_clip" },
  people: { emoji: "🧑", label: "People", default_mode: "whole_clip" },
  aerials: { emoji: "🤸", label: "Aerials", default_mode: "segment_window" }
};
state.catalogByTopic = {
  songs: [
    { id: "shiny_stockings", title: "Shiny Stockings", in_catalog: true },
    { id: "one_oclock_jump", title: "One O'Clock Jump", in_catalog: true },
    { id: "splanky", title: "Splanky", in_catalog: true }
  ],
  bands: [
    { id: "count_basie_orchestra", title: "Count Basie Orchestra", in_catalog: true }
  ],
  people: [
    { id: "ella_fitzgerald", title: "Ella Fitzgerald", in_catalog: true, categories: ["musician"], historical_figure: false }
  ],
  aerials: [
    { id: "a-frame", title: "A-Frame", in_catalog: true }
  ]
};

// 1. Open Edit (E) on a whole-clip music proposal -> full-width edit-box, Song clear/browse buttons, & Performers stack mount synchronously
state.topic = "music";
state.items = [{
  row_key: "whole_music:music",
  proposal_key: "whole_music:music",
  clip_id: "whole_music",
  item_topic: "music",
  title: "Whole Music Clip",
  structural_scope: "other",
  frontmatter_topic_status: "unreviewed",
  scope_kind: "whole_clip",
  tier: "gemini_verified",
  confidence: 0.94,
  decision: "pending",
  effective_payload: { global: { song: "shiny_stockings" } },
  signals: {}
}];
state.editingKey = "whole_music:music";
renderRows();
flushTimeouts();

const cardRow1 = byId["rowsList"].querySelector(".card-row");
const editBox1 = byId["rowsList"].querySelector(".edit-box");
assert(editBox1 && editBox1.parentNode === cardRow1, "Expected .edit-box to span full .card-row width");

const songHost = byId["edMusicSongHost"];
const perfsHost = byId["edMusicPerformersHost"];
assert(songHost && songHost.querySelectorAll(".ac-input").length === 1, "Song input did not mount");
assert(perfsHost && perfsHost.querySelectorAll(".ac-input").length === 1, "Performers input did not mount");
const songClearBtn = songHost.querySelector(".ac-clear-btn");
const songBrowseBtn = songHost.querySelector(".ac-browse-btn");
assert(songClearBtn && !songClearBtn.hidden, "Expected visible Song clear (✕) button when song is pre-filled");
assert(songBrowseBtn, "Expected Song browse-all (▾) toggle button");

// 2. Selecting a DIFFERENT song: clicking ▾ while 'Shiny Stockings' is selected shows ALL songs (not just Shiny Stockings);
//    clicking ✕ clears & opens catalog; selecting 'One O'Clock Jump' switches song cleanly
const sInp = songHost.querySelectorAll(".ac-input")[0];
const sMenu = songHost.querySelectorAll(".ac-menu")[0];
assert(sInp.value === "Shiny Stockings", "Expected pre-filled song Shiny Stockings");
songBrowseBtn.click();
assert(!sMenu.hidden && sMenu.querySelectorAll(".ac-item").length === 3, "Browse-all (▾) should list all 3 catalog songs");
songClearBtn.click();
assert(sInp.value === "" && songClearBtn.hidden, "Clicking Song ✕ should clear value and hide ✕");
assert(!sMenu.hidden && sMenu.querySelectorAll(".ac-item").length === 3, "Clearing song should open full song catalog");
const oneOclockItem = sMenu.querySelectorAll(".ac-item").find(el => el.querySelector(".ac-item-main").textContent.includes("One O'Clock Jump"));
assert(oneOclockItem, "Expected One O'Clock Jump in song dropdown");
oneOclockItem.onmousedown({ preventDefault() {} });
assert(sInp.value === "One O'Clock Jump", "Clicking dropdown item should select One O'Clock Jump, got: " + sInp.value);

// 3. Typing one or more performers:
//    - Empty trailing performer line hides ✕
//    - Pressing Enter (without ArrowDown) on 'Count Basie' commits literal custom soloist 'Count Basie' WITHOUT clobbering to 'Count Basie Orchestra'
//    - Pressing Tab on 'ella' completes 'Ella Fitzgerald' & spawns line 3
//    - Typing a 3rd performer 'The Careless Lovers' + pressing Enter + pressing Enter on blank line 4 submits draft
const addPerfBtn = perfsHost.querySelector(".ac-add-btn");
assert(addPerfBtn && addPerfBtn.textContent.includes("+ Add performer"), "'+ Add performer' button missing");
const pInp1 = perfsHost.querySelectorAll(".ac-input")[0];
assert(perfsHost.querySelectorAll(".ac-clear-btn")[0].hidden === true, "Empty trailing performer row should hide ✕");
pInp1.value = "Count Basie";
pInp1.dispatchEvent({ type: "input" });
const enterLiteralEv = pInp1.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false });
assert(enterLiteralEv.defaultPrevented === true, "Enter on non-empty performer line should commit row");
assert(pInp1.value === "Count Basie", "Enter without ArrowDown must preserve literal 'Count Basie', got: " + pInp1.value);
assert(perfsHost.querySelectorAll(".ac-clear-btn")[0].hidden === false, "Filled performer row should show ✕");
assert(perfsHost.querySelectorAll(".ac-input").length === 2, "Enter on performer line 1 should spawn empty line 2");

const pInp2 = perfsHost.querySelectorAll(".ac-input")[1];
pInp2.value = "ella";
pInp2.dispatchEvent({ type: "input" });
const tabEv2 = pInp2.dispatchEvent({ type: "keydown", key: "Tab", shiftKey: false });
assert(tabEv2.defaultPrevented === true && pInp2.value === "Ella Fitzgerald", "Tab did not complete Ella Fitzgerald");
assert(perfsHost.querySelectorAll(".ac-input").length === 3, "Tab accepting performer 2 should spawn empty line 3");

const pInp3 = perfsHost.querySelectorAll(".ac-input")[2];
pInp3.value = "The Careless Lovers";
pInp3.dispatchEvent({ type: "input" });
pInp3.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false });
assert(perfsHost.querySelectorAll(".ac-input").length === 4, "Expected empty trailing line 4");
const pInp4 = perfsHost.querySelectorAll(".ac-input")[3];
pInp4.dispatchEvent({ type: "keydown", key: "Enter", shiftKey: false });
assert(posted.length === 1, "Enter on blank trailing performer row should submit Update Draft");
assert(posted[0].body.mode === "whole_clip", "Expected whole_clip mode");
assert(posted[0].body.song === "One O'Clock Jump", "Expected updated song One O'Clock Jump");
assert(
  JSON.stringify(posted[0].body.performers) === JSON.stringify(["Count Basie", "Ella Fitzgerald", "The Careless Lovers"]),
  "Unexpected performers list: " + JSON.stringify(posted[0].body.performers)
);

// 4. Multi-segment card & editor flow:
//    - Card-level ✕ removes a segment in 1 click
//    - Card-level ✎ opens segment editor focused on that segment
//    - '+ Below' inserts a segment between #1 and #2
//    - Editing segment details (times, different song, multiple performers) and clicking card-level '✓ Complete (A)' saves open editor edits!
//    - Removing ALL segments down to 0 renders empty state and posts segments: []
posted.length = 0;
state.editingKey = null;
state.items = [{
  row_key: "multi_music:music",
  proposal_key: "multi_music:music",
  clip_id: "multi_music",
  item_topic: "music",
  title: "Multi Segment Music Clip",
  structural_scope: "other",
  frontmatter_topic_status: "unreviewed",
  scope_kind: "multi_segment",
  tier: "gemini_verified",
  confidence: 0.91,
  decision: "pending",
  effective_payload: {
    segments: [
      { id: "noise_intro_1", start_time: "0:00", end_time: "0:04", performers: ["count_basie_orchestra"] },
      { id: "shiny_stockings_2", start_time: "0:05", end_time: "2:10", song: "shiny_stockings", performers: ["count_basie_orchestra"] },
      { id: "splanky_3", start_time: "2:30", end_time: "4:45", song: "splanky", performers: ["count_basie_orchestra"] }
    ]
  },
  signals: {}
}];
renderRows();
flushTimeouts();

const cardDelBtns = byId["rowsList"].querySelectorAll(".card-seg-del-btn");
assert(cardDelBtns.length === 3, "Expected 3 card-level segment ✕ remove buttons");
cardDelBtns[0].click();
assert(posted.length === 1 && posted[0].body.mode === "multi_segment", "Card segment ✕ should POST multi_segment edit");
assert(posted[0].body.segments.length === 2 && posted[0].body.segments[0].id === "shiny_stockings_2", "Card ✕ did not drop segment #1");

// Update state to reflect remaining 2 segments and click ✎ on segment #1
posted.length = 0;
state.items[0].effective_payload.segments = [
  { id: "shiny_stockings_2", start_time: "0:05", end_time: "2:10", song: "shiny_stockings", performers: ["count_basie_orchestra"] },
  { id: "splanky_3", start_time: "2:30", end_time: "4:45", song: "splanky", performers: ["count_basie_orchestra"] }
];
renderRows();
flushTimeouts();
const cardEditBtns = byId["rowsList"].querySelectorAll(".card-seg-edit-btn");
assert(cardEditBtns.length === 2, "Expected 2 card-level segment ✎ edit buttons");
cardEditBtns[0].click();
flushTimeouts();

const segsPane = byId["edMusicSegsPane"];
assert(!segsPane.hidden, "Clicking card ✎ should open Song Segments pane");
assert(segsPane.querySelectorAll(".music-seg-edit-row").length === 2, "Expected 2 segment cards in editor");

// Click '+ Below' on segment #1 -> inserts segment #2 spanning 2:10 - 2:30 inheriting Count Basie Orchestra
segsPane.querySelectorAll(".ms-insert-below")[0].click();
let segRows = segsPane.querySelectorAll(".music-seg-edit-row");
assert(segRows.length === 3, "'+ Below' should insert a 3rd segment row");
assert(segRows[1].querySelector(".ms-st").value === "2:10" && segRows[1].querySelector(".ms-et").value === "2:30", "Inserted segment should span 2:10 -> 2:30");

// Edit inserted segment #2 details (select song One O'Clock Jump + add second performer Ella Fitzgerald)
const insSongInp = segRows[1].querySelector(".ms-song-host").querySelectorAll(".ac-input")[0];
insSongInp.value = "one o";
insSongInp.dispatchEvent({ type: "input" });
insSongInp.dispatchEvent({ type: "keydown", key: "Tab", shiftKey: false });
assert(insSongInp.value === "One O'Clock Jump", "Inserted segment song completion failed");

const insPerfInputs = segRows[1].querySelector(".ms-perfs-host").querySelectorAll(".ac-input");
assert(insPerfInputs[0].value === "Count Basie Orchestra", "Inserted segment should inherit Count Basie Orchestra");
insPerfInputs[1].value = "ella";
insPerfInputs[1].dispatchEvent({ type: "input" });
insPerfInputs[1].dispatchEvent({ type: "keydown", key: "Tab", shiftKey: false });

// Click card-level '✓ Complete (A)' while editor is open -> must save & approve open edits instead of discarding!
const cardCompleteBtn = byId["rowsList"].querySelector(".actions-col").querySelector(".btn-accept");
cardCompleteBtn.click();
flushTimeouts();
assert(posted.length === 1 && posted[0].url === "/api/edit", "Card ✓ Complete (A) with open editor must POST /api/edit");
assert(posted[0].body.approve_now === true && posted[0].body.review_status === "complete", "Expected approve_now=true");
assert(posted[0].body.segments.length === 3, "Expected all 3 edited segments to be saved");
assert(posted[0].body.segments[1].song === "One O'Clock Jump", "Expected edited segment #2 song");
assert(
  JSON.stringify(posted[0].body.segments[1].performers) === JSON.stringify(["Count Basie Orchestra", "Ella Fitzgerald"]),
  "Expected 2 performers on edited segment #2"
);

// Re-open editor and remove ALL segments down to 0 -> renders empty state and posts segments: []
posted.length = 0;
state.editingKey = "multi_music:music";
renderRows();
flushTimeouts();
while (byId["edMusicSegsPane"].querySelectorAll(".ms-del").length > 0) {
  byId["edMusicSegsPane"].querySelectorAll(".ms-del")[0].click();
}
assert(byId["edMusicSegsPane"].querySelector(".music-seg-empty") !== null, "Removing all segments should show .music-seg-empty");
byId["btnMusicDraft"].click();
assert(posted.length === 1 && posted[0].body.mode === "multi_segment" && posted[0].body.segments.length === 0, "Saving 0 segments should POST segments: []");

// 5. People whole-clip and aerials segment-window editors mount synchronously with zero errors
state.topic = "people";
state.items = [{
  row_key: "p1:people", proposal_key: "p1:people", clip_id: "p1", item_topic: "people",
  title: "People Clip", structural_scope: "couple", frontmatter_topic_status: "unreviewed",
  scope_kind: "whole_clip", tier: "needs_escalation", confidence: 0, decision: "pending",
  effective_payload: { global: { people: ["ella_fitzgerald"] } }, signals: {}
}];
state.editingKey = "p1:people";
renderRows();
flushTimeouts();
assert(byId["rowsList"].querySelectorAll(".ac-input").length === 2, "Expected 1 filled + 1 blank line for people editor");

state.topic = "aerials";
state.items = [{
  row_key: "a1:aerials", proposal_key: "a1:aerials", clip_id: "a1", item_topic: "aerials",
  title: "Aerial Clip", structural_scope: "other", frontmatter_topic_status: "unreviewed",
  scope_kind: "segment_window", tier: "needs_escalation", confidence: 0, decision: "pending",
  effective_payload: {}, signals: {}
}];
state.editingKey = "a1:aerials";
renderRows();
flushTimeouts();
assert(byId["edTagHost"] && byId["edTagHost"].querySelectorAll(".ac-input").length === 1, "Expected aerials segment tag input");

if (typeof print === "function") print("STUDIO_GJS_RUNTIME_OK");
"""
        )

        with tempfile.TemporaryDirectory() as tmp:
            js_path = Path(tmp) / "studio_runtime_test.js"
            js_path.write_text(harness, encoding="utf-8")
            proc = subprocess.run([js_bin, str(js_path)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, f"JS runtime test failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")

    def test_music_segment_add_remove_edit_and_reconcile_disk_segments(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request
        from scripts.tagging.review_ui import StudioHandler

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._seed_music_repo(root)
            (root / "_songs" / "one_oclock_jump.md").write_text(
                "---\nlayout: post\ntitle: One O'Clock Jump\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "existing_music_segs.md").write_text(
                "---\n"
                "layout: post\n"
                "title: Existing Music Segments Clip\n"
                "youtube_id: YT_MSEGS\n"
                "event: ilhc_2022\n"
                "segments:\n"
                "  - id: seg_keep\n"
                "    start_time: 0:00\n"
                "    end_time: 1:00\n"
                "    song: shiny_stockings\n"
                "    performers:\n"
                "      - count_basie_orchestra\n"
                "      - ella_fitzgerald\n"
                "  - id: seg_drop\n"
                "    start_time: 1:00\n"
                "    end_time: 2:00\n"
                "    song: one_oclock_jump\n"
                "    performers:\n"
                "      - count_basie_orchestra\n"
                "  - id: seg_shared\n"
                "    start_time: 2:00\n"
                "    end_time: 2:30\n"
                "    people:\n"
                "      - ella_fitzgerald\n"
                "    song: shiny_stockings\n"
                "    performers:\n"
                "      - ella_fitzgerald\n"
                "---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "reset_scope_clip.md").write_text(
                "---\nlayout: post\ntitle: Reset Scope Clip\nyoutube_id: YT_RSTS\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )

            db_path = root / ".tagging" / "workspace.sqlite3"
            conn = open_workspace_db(db_path)
            sync_workspace(conn, root)
            with conn:
                # Seed a row with stale scope_kind='verify_empty' despite whole-clip song/performers -> healed on sync
                upsert_proposal(
                    conn,
                    proposal_key="reset_scope_clip:music",
                    clip_id="reset_scope_clip",
                    topic="music",
                    scope_kind="verify_empty",
                    tier="gemini_verified",
                    rung_used=3,
                    confidence=0.95,
                    proposed_payload={
                        "global": {"song": "shiny_stockings", "performers": ["count_basie_orchestra"]},
                        "review_status": {"music": "complete"},
                    },
                    signals={"resolution_method": "gemini_music_video"},
                )
            sync_workspace(conn, root)
            healed_scope = conn.execute(
                "SELECT scope_kind FROM proposals WHERE proposal_key = 'reset_scope_clip:music'"
            ).fetchone()["scope_kind"]
            self.assertEqual(healed_scope, "whole_clip")
            conn.close()

            class SegEditHandler(StudioHandler):
                pass

            SegEditHandler.db_path = db_path
            SegEditHandler.repo_root = root
            SegEditHandler.auth_token = None

            srv = ThreadingHTTPServer(("127.0.0.1", 0), SegEditHandler)
            port = srv.server_address[1]
            t = threading.Thread(target=srv.serve_forever, daemon=True)
            t.start()

            def post_json(path: str, payload: dict) -> dict:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}{path}",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                return json.loads(urllib.request.urlopen(req, timeout=5).read().decode("utf-8"))

            def get_json(path: str) -> dict:
                return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5).read().decode("utf-8"))

            try:
                # 1. Unreviewed clip with on-disk music segments exposes those segments in /api/items
                unrev = get_json("/api/items?topic=music&view=unreviewed_clips")["items"]
                ex_item = next(x for x in unrev if x["clip_id"] == "existing_music_segs")
                self.assertEqual(ex_item["scope_kind"], "multi_segment")
                self.assertEqual([s["id"] for s in ex_item["effective_payload"]["segments"]], ["seg_keep", "seg_drop", "seg_shared"])

                # 2. Removing all segments on reset_scope_clip transitions scope_kind -> verify_empty,
                #    and reset_draft restores scope_kind -> whole_clip
                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "reset_scope_clip:music",
                        "clip_id": "reset_scope_clip",
                        "topic": "music",
                        "mode": "multi_segment",
                        "segments": [],
                        "review_status": "complete",
                        "approve_now": False,
                    },
                )
                pend_after_empty = get_json("/api/items?topic=music&view=pending")["items"]
                rst_item = next(x for x in pend_after_empty if x["clip_id"] == "reset_scope_clip")
                self.assertEqual(rst_item["scope_kind"], "verify_empty")

                post_json(
                    "/api/edit",
                    {
                        "proposal_key": "reset_scope_clip:music",
                        "clip_id": "reset_scope_clip",
                        "topic": "music",
                        "mode": "reset_draft",
                    },
                )
                pend_after_reset = get_json("/api/items?topic=music&view=pending")["items"]
                rst_restored = next(x for x in pend_after_reset if x["clip_id"] == "reset_scope_clip")
                self.assertEqual(rst_restored["scope_kind"], "whole_clip")
                self.assertEqual(rst_restored["effective_payload"]["global"]["song"], "shiny_stockings")

                # 3. Edit existing_music_segs:
                #    - Modify seg_keep bounds, select a different song ('One O'Clock Jump'), & replace performers
                #    - Remove seg_drop (pure music segment -> deleted on apply) & seg_shared's music (keeps people!)
                #    - Add a brand-new segment ('Rhythm Cone' by 'Wycliffe Gordon')
                post_json(
                    "/api/edit",
                    {
                        "clip_id": "existing_music_segs",
                        "topic": "music",
                        "mode": "multi_segment",
                        "segments": [
                            {
                                "id": "seg_keep",
                                "start_time": "0:05",
                                "end_time": "1:05",
                                "song": "One O'Clock Jump",
                                "performers": ["Ella Fitzgerald", "Wycliffe Gordon"],
                            },
                            {
                                "start_time": "1:10",
                                "end_time": "1:55",
                                "song": "Rhythm Cone",
                                "performers": ["Wycliffe Gordon"],
                            },
                        ],
                        "performer_kinds": {"wycliffe_gordon": "people"},
                        "review_status": "complete",
                        "approve_now": True,
                    },
                )
                apply_res = post_json("/api/apply", {})
                self.assertEqual(apply_res["errors"], [])
            finally:
                srv.shutdown()
                srv.server_close()

            fm_out, _ = load_frontmatter(root / "_clips" / "existing_music_segs.md")
            out_segs = {s["id"]: s for s in fm_out["segments"]}
            self.assertNotIn("seg_drop", out_segs)
            self.assertIn("seg_keep", out_segs)
            self.assertEqual(out_segs["seg_keep"]["start_time"], "0:05")
            self.assertEqual(out_segs["seg_keep"]["end_time"], "1:05")
            self.assertEqual(out_segs["seg_keep"]["song"], "one_oclock_jump")
            self.assertEqual(out_segs["seg_keep"]["performers"], ["ella_fitzgerald", "wycliffe_gordon"])

            self.assertIn("rhythm_cone_2", out_segs)
            self.assertEqual(out_segs["rhythm_cone_2"]["song"], "rhythm_cone")
            self.assertEqual(out_segs["rhythm_cone_2"]["performers"], ["wycliffe_gordon"])

            self.assertIn("seg_shared", out_segs)
            self.assertEqual(out_segs["seg_shared"]["people"], ["ella_fitzgerald"])
            self.assertNotIn("song", out_segs["seg_shared"])
            self.assertNotIn("performers", out_segs["seg_shared"])

            self.assertTrue((root / "_songs" / "rhythm_cone.md").is_file())
            wg_fm, _ = load_frontmatter(root / "_people" / "wycliffe_gordon.md")
            self.assertIn("musician", wg_fm.get("categories", []))

            ps_mod = load_parse_submission_module(root)
            self.assertEqual(ps_mod.validate_all_clips(root), [])
            self.assertEqual(ps_mod.validate_all_bands(root), [])


class TestNoiseFiltersAndWorkspaceHandoff(unittest.TestCase):
    def test_expanded_event_and_division_noise_stripping(self):
        cases = [
            ("ULHS 2007 - Fast Swing Finals - Alice Mei & Remy Kouame", ["Alice Mei", "Remy Kouame"]),
            ("Lindy Focus XV - Open Strictly - Peter Strom & Naomi Uyama", ["Peter Strom", "Naomi Uyama"]),
            ("The Snowball 2019 - Champions Cup - Nils Andren & Bianca Locatelli", ["Nils Andren", "Bianca Locatelli"]),
            ("Herräng 2005 - Cabaret - Frankie Manning & Angela Andrew", ["Frankie Manning", "Angela Andrew"]),
            ("Midwest Lindy Fest 2023 - Finals - Ryan Calloway & Ann Mony", ["Ryan Calloway", "Ann Mony"]),
            ("Swing Out NH 2024 - Teacher Demo - Catalina Perez & David Rehm", ["Catalina Perez", "David Rehm"]),
            ("Savoy Cup 2022 - Champions Cup - Marie Ndiaye & Felix Berghall", ["Marie Ndiaye", "Felix Berghall"]),
            ("ESDC 2014 - Strictly Lindy - Pontus Persson & Isabella Gregorio", ["Pontus Persson", "Isabella Gregorio"]),
            ("All Balboa Weekend 2018 - American Classic Balboa - Nick Williams & Sylvia Sykes", ["Nick Williams", "Sylvia Sykes"]),
            ("Great Lakes Balboa Escape 2023 - ELEF Shuffle Finals - Kate Hedin & Dee Mathews", ["Kate Hedin", "Dee Mathews"]),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                parsed = parse_clip_title_structure(title)
                self.assertEqual(parsed["bucket"], "two_dancer")
                self.assertEqual(parsed["raw_names"], expected)

    def test_wave1_noise_filters_music_and_desc_names(self) -> None:
        from scripts.tagging.topics.music import _clean_music_value, _split_performer_credit
        from scripts.tagging.topics.people import (
            extract_full_names_from_description,
            parse_clip_title_structure,
        )

        # Music cleaning: BOM + trailing comma, inline movie/album & URL tails
        self.assertEqual(_clean_music_value("Team up,\ufeff"), "Team up")
        self.assertEqual(
            _split_performer_credit("Vishal-Shekar from the movie Channai Express")[0]["name"],
            "Vishal-Shekar",
        )
        self.assertEqual(
            _split_performer_credit("Naomi Uyama and her Handsome Devils: http://www.example.com")[0]["name"],
            "Naomi Uyama and her Handsome Devils",
        )

        # Title parsing: verbs, Show/Performance prefixes/suffixes, "Jack and Jill" with "and"
        p1 = parse_clip_title_structure("Max Pitruzzella and Annie Trudeau perform at Lindyfest 2010")
        self.assertEqual(p1["bucket"], "two_dancer")
        self.assertEqual(p1["raw_names"], ["Max Pitruzzella", "Annie Trudeau"])

        p2 = parse_clip_title_structure("MWLF Show Carl Nelson & Joanna Lucero")
        self.assertEqual(p2["bucket"], "two_dancer")
        self.assertEqual(p2["raw_names"], ["Carl Nelson", "Joanna Lucero"])

        p3 = parse_clip_title_structure("Lindy Focus XII: Shesha & Irina Performance")
        self.assertEqual(p3["bucket"], "two_dancer")
        self.assertEqual(p3["raw_names"], ["Shesha", "Irina"])

        p4 = parse_clip_title_structure("MWLF 2012 fundy Jack and Jill finals")
        self.assertEqual(p4["bucket"], "multi_couple")
        self.assertEqual(p4["raw_names"], [])

        # Description full-name extraction: sentence-ending period and hyphenated uppercase
        self.assertEqual(
            extract_full_names_from_description(
                "Frances Wolfe and Maddie Rode. Winners of our challenge.", ["Maddie"]
            ),
            {"maddie": "Maddie Rode"},
        )
        self.assertEqual(
            extract_full_names_from_description("Alain Wong and Gen St-Lo perform.", ["Gen"]),
            {"gen": "Gen St-Lo"},
        )

    def test_workspace_handoff_and_staged_proposal_promotion(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            wt_root = base / "worktree"
            main_root = base / "main"
            _seed_temp_repo(wt_root)
            _seed_temp_repo(main_root)

            # Worktree has one brand-new clip not yet merged into main_root
            new_clip_content = (
                "---\nlayout: post\ntitle: ULHS 2007 - Classic - Alice Mei & Remy Kouame\n"
                "youtube_id: ulhs2007001\nevent: ilhc_2022\nclip_type: competition\n---\n"
            )
            (wt_root / "_clips" / "ulhs_2007_alice_remy.md").write_text(new_clip_content, encoding="utf-8")

            wt_db = wt_root / ".tagging" / "workspace.sqlite3"
            main_db = main_root / ".tagging" / "workspace.sqlite3"

            # Seed main checkout: existing accepted/rejected decision on full_name_couple must never be clobbered
            mconn = open_workspace_db(main_db)
            try:
                sync_workspace(mconn, main_root)
                with mconn:
                    upsert_proposal(
                        mconn,
                        proposal_key="full_name_couple:people:whole",
                        clip_id="full_name_couple",
                        topic="people",
                        scope_kind="whole_clip",
                        tier="high_confidence",
                        rung_used=1,
                        confidence=0.96,
                        proposed_payload={"global": {"people": ["pamela_gaizutyte"]}},
                        signals={"method": "manual"},
                    )
                    mconn.execute(
                        "UPDATE proposals SET decision = 'rejected', reason_code = 'manual' "
                        "WHERE proposal_key = 'full_name_couple:people:whole'"
                    )
            finally:
                mconn.close()

            # Seed worktree: yt_metadata, gemini_cache, one existing-clip proposal, one new-clip proposal
            wconn = open_workspace_db(wt_db)
            try:
                sync_workspace(wconn, wt_root)
                with wconn:
                    wconn.execute(
                        "INSERT INTO yt_metadata (youtube_id, description, duration_sec, channel, chapters_json, fetched_at) "
                        "VALUES ('ulhs2007001', 'Alice Mei and Remy Kouame in ULHS 2007', 210.0, 'LindyShowdown', '[]', '2026-01-01T00:00:00Z')"
                    )
                    wconn.execute(
                        "INSERT INTO gemini_cache (cache_key, clip_id, topic, rung, model, response_json, tokens_used, created_at) "
                        "VALUES ('ck1', 'ulhs_2007_alice_remy', 'people', 2, 'gemini', '{}', 100, '2026-01-01T00:00:00Z')"
                    )
                ks_wt = load_knowledge_store(wt_root)
                run_proposer_for_topic(wconn, ks_wt, topic="people", repo_root=wt_root, escalate="none")
                run_proposer_for_topic(wconn, ks_wt, topic="routines", repo_root=wt_root, escalate="none")
            finally:
                wconn.close()

            # 1. Dry-run does not modify main_db
            rc_dry = tag_clips.main(
                ["handoff", "--from-db", str(wt_db), "--to-db", str(main_db), "--dry-run"]
            )
            self.assertEqual(rc_dry, 0)
            mconn = open_workspace_db(main_db)
            try:
                self.assertEqual(mconn.execute("SELECT COUNT(*) FROM staged_proposals").fetchone()[0], 0)
                self.assertEqual(mconn.execute("SELECT COUNT(*) FROM yt_metadata").fetchone()[0], 0)
            finally:
                mconn.close()

            # 2. Live handoff parks new-clip proposal into staged_proposals & preserves rejected review
            rc_live = tag_clips.main(["handoff", "--from-db", str(wt_db), "--to-db", str(main_db)])
            self.assertEqual(rc_live, 0)
            mconn = open_workspace_db(main_db)
            try:
                self.assertEqual(mconn.execute("SELECT COUNT(*) FROM yt_metadata").fetchone()[0], 1)
                self.assertEqual(mconn.execute("SELECT COUNT(*) FROM gemini_cache").fetchone()[0], 1)
                fc_dec = mconn.execute(
                    "SELECT decision FROM proposals WHERE proposal_key = 'full_name_couple:people:whole'"
                ).fetchone()["decision"]
                self.assertEqual(fc_dec, "rejected")
                staged_cnt = mconn.execute(
                    "SELECT COUNT(*) FROM staged_proposals WHERE clip_id = 'ulhs_2007_alice_remy'"
                ).fetchone()[0]
                self.assertEqual(staged_cnt, 1)

                # Survives sync_workspace() while clip is not yet checked out on main_root
                sync_workspace(mconn, main_root)
                self.assertEqual(
                    mconn.execute(
                        "SELECT COUNT(*) FROM staged_proposals WHERE clip_id = 'ulhs_2007_alice_remy'"
                    ).fetchone()[0],
                    1,
                )

                # Existing-clip proposal (solo_tranky_clip routines) landed directly in live proposals
                live_routine = mconn.execute(
                    "SELECT decision FROM proposals WHERE proposal_key = 'solo_tranky_clip:routines:whole'"
                ).fetchone()
                self.assertIsNotNone(live_routine)
                self.assertEqual(live_routine["decision"], "pending")

                # 3. Once the new clip lands on main_root, sync_workspace() auto-promotes staged proposal!
                (main_root / "_clips" / "ulhs_2007_alice_remy.md").write_text(new_clip_content, encoding="utf-8")
                s_stats = sync_workspace(mconn, main_root)
                self.assertEqual(s_stats["promoted_staged"], 1)
                self.assertEqual(mconn.execute("SELECT COUNT(*) FROM staged_proposals").fetchone()[0], 0)
                promoted_row = mconn.execute(
                    "SELECT decision, tier FROM proposals WHERE proposal_key = 'ulhs_2007_alice_remy:people:whole'"
                ).fetchone()
                self.assertIsNotNone(promoted_row)
                self.assertEqual(promoted_row["decision"], "pending")
                self.assertEqual(promoted_row["tier"], "high_confidence")
            finally:
                mconn.close()

    def test_cached_knowledge_store_incremental_feedback_and_apply_invalidation(self) -> None:
        from unittest import mock
        import scripts.tagging.knowledge as kmod
        from scripts.tagging.applier import apply_approved_proposals
        from scripts.tagging.db import get_cached_local_backups, open_workspace_db, sync_workspace, upsert_proposal
        from scripts.tagging.knowledge import (
            get_cached_knowledge_store,
            invalidate_knowledge_store_cache,
            persist_feedback_learning,
            update_cached_knowledge_store_from_feedback,
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            data_dir = root / "scripts" / "tagging" / "data"
            invalidate_knowledge_store_cache(root)

            # 1. Cold load parses .md frontmatter once; subsequent calls hit in-memory cache with 0 file reads
            ks1 = get_cached_knowledge_store(root)
            self.assertTrue(ks1.is_in_catalog("people", "felix_berghall"))
            with mock.patch.object(kmod, "load_frontmatter", wraps=kmod.load_frontmatter) as spy_fm:
                ks2 = get_cached_knowledge_store(root)
                self.assertEqual(spy_fm.call_count, 0)
                self.assertIs(ks1, ks2)

            # 2. Incremental feedback learning updates cached KnowledgeStore in-memory without re-reading .md or .yml
            learn_res = persist_feedback_learning(
                topic="people",
                action="revised",
                proposed_payload={"global": {"people": ["coline_morel"]}},
                final_payload={
                    "global": {"people": ["coline_morel", "tom_dupont"]},
                    "new_stubs": [
                        {"collection": "people", "id": "coline_morel", "title": "Coline Morel"},
                        {"collection": "people", "id": "tom_dupont", "title": "Tom Dupont"},
                    ],
                },
                raw_name_tokens=["Coline M.", "Tom Dupont"],
                event_id="ilhc_2022",
                data_dir=data_dir,
            )
            ver_pair = update_cached_knowledge_store_from_feedback(root, learn_res["delta"], data_dir=data_dir)
            self.assertIsNotNone(ver_pair)

            with (
                mock.patch.object(kmod, "load_frontmatter", wraps=kmod.load_frontmatter) as spy_fm,
                mock.patch.object(kmod, "_read_yaml_file", wraps=kmod._read_yaml_file) as spy_yml,
            ):
                ks3 = get_cached_knowledge_store(root)
                self.assertEqual(spy_fm.call_count, 0)
                self.assertEqual(spy_yml.call_count, 0)
                self.assertEqual(ks3.aliases.get("coline m"), "coline_morel")
                self.assertGreaterEqual(ks3.partnership_score("coline_morel", "tom_dupont"), 1)
                self.assertIn("coline_morel", ks3.event_rosters["ilhc_2022"])

            # 3. External YAML edit reloads only YAML overlay while reusing cached Markdown corpus (0 load_frontmatter calls)
            (data_dir / "music_aliases.yml").write_text(
                "schema_version: 1\nsong_aliases:\n  splanky live: splanky\nperformer_aliases: {}\nperformer_kinds: {}\ndisplay_names:\n  splanky: Splanky\n",
                encoding="utf-8",
            )
            with mock.patch.object(kmod, "load_frontmatter", wraps=kmod.load_frontmatter) as spy_fm:
                ks4 = get_cached_knowledge_store(root)
                self.assertEqual(spy_fm.call_count, 0)
                self.assertEqual(ks4.resolve_music_alias("songs", "Splanky Live"), "splanky")

            # 4. apply_approved_proposals invalidates KnowledgeStore cache so new on-disk stubs enter catalog
            conn = open_workspace_db(root / ".tagging" / "workspace.sqlite3")
            try:
                sync_workspace(conn, root)
                with conn:
                    upsert_proposal(
                        conn,
                        proposal_key="full_name_couple:people:whole",
                        clip_id="full_name_couple",
                        topic="people",
                        scope_kind="whole_clip",
                        tier="high_confidence",
                        rung_used=1,
                        confidence=0.96,
                        proposed_payload={
                            "global": {"people": ["brand_new_dancer"]},
                            "new_stubs": [{"collection": "people", "id": "brand_new_dancer", "title": "Brand New Dancer"}],
                            "review_status": {"people": "complete"},
                        },
                        signals={"resolution_method": "manual"},
                    )
                    conn.execute(
                        "UPDATE proposals SET decision = 'accepted' WHERE proposal_key = 'full_name_couple:people:whole'"
                    )
                self.assertFalse(get_cached_knowledge_store(root).is_in_catalog("people", "brand_new_dancer"))
                apply_approved_proposals(conn, repo_root=root, dry_run=False)
                self.assertTrue(get_cached_knowledge_store(root).is_in_catalog("people", "brand_new_dancer"))
            finally:
                conn.close()

            # 5. Cached ./backup/ index reuses results and invalidates when new files land
            bdir = root / "backup"
            bdir.mkdir(parents=True, exist_ok=True)
            (bdir / "aaaaaaaaaaa.mp4").write_bytes(b"mp4data")
            b1 = get_cached_local_backups(bdir, repo_root=root)
            self.assertIn("aaaaaaaaaaa", b1)
            (bdir / "bbbbbbbbbbb.webm").write_bytes(b"webmdata")
            b2 = get_cached_local_backups(bdir, repo_root=root)
            self.assertIn("bbbbbbbbbbb", b2)

    def test_targeted_people_sibling_refresh_skips_unrelated_and_noop_decisions(self) -> None:
        from unittest import mock
        import scripts.tagging.review_ui as rui
        from scripts.tagging.db import open_workspace_db, sync_workspace, upsert_proposal
        from scripts.tagging.knowledge import invalidate_knowledge_store_cache, load_knowledge_store
        from scripts.tagging.review_ui import _record_decision_and_learn
        from scripts.tagging.topics import run_proposer_for_topic

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            _seed_temp_repo(root)
            # Add two unrelated ambiguous first-name couple clips and one matching Coline & Tom clip
            (root / "_clips" / "unrelated_zara_quinn.md").write_text(
                "---\nlayout: post\ntitle: ILHC 2022 - Zara & Quinn\nyoutube_id: zzzzzzzzz01\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "unrelated_hanna_mattias.md").write_text(
                "---\nlayout: post\ntitle: ILHC 2022 - Hanna & Mattias\nyoutube_id: zzzzzzzzz02\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            (root / "_clips" / "solo_nils.md").write_text(
                "---\nlayout: post\ntitle: ILHC 2022 Solo Jazz - Nils Andren\nyoutube_id: zzzzzzzzz03\nevent: ilhc_2022\n---\n",
                encoding="utf-8",
            )
            invalidate_knowledge_store_cache(root)

            conn = open_workspace_db(root / ".tagging" / "workspace.sqlite3")
            try:
                sync_workspace(conn, root)
                ks = load_knowledge_store(root)
                run_proposer_for_topic(conn, ks, topic="people", repo_root=root, escalate="none")

                # Pre-populate solo_nils in event_rosters so accepting solo_nils again is a true learning no-op
                upsert_proposal(
                    conn,
                    proposal_key="empty_people_check:people:manual",
                    clip_id="solo_tranky_clip",
                    topic="people",
                    scope_kind="verify_empty",
                    tier="high_confidence",
                    rung_used=1,
                    confidence=1.0,
                    proposed_payload={"review_status": {"people": "complete"}},
                    signals={"resolution_method": "manual_review"},
                    overwrite_reviewed=True,
                )

                # 1. Accepting a 0-person verify_empty row learns nothing -> 0 resolve_couple_tokens calls
                with mock.patch.object(rui, "resolve_couple_tokens", wraps=rui.resolve_couple_tokens) as spy_res:
                    up0 = _record_decision_and_learn(
                        conn,
                        repo_root=root,
                        proposal_key="empty_people_check:people:manual",
                        action="accepted",
                        review_status="complete",
                    )
                    self.assertEqual(up0, 0)
                    self.assertEqual(spy_res.call_count, 0)

                # 2. Rejecting a people proposal -> 0 resolve_couple_tokens calls
                with mock.patch.object(rui, "resolve_couple_tokens", wraps=rui.resolve_couple_tokens) as spy_res:
                    up_rej = _record_decision_and_learn(
                        conn,
                        repo_root=root,
                        proposal_key="solo_nils:people:whole",
                        action="rejected",
                        review_status="unreviewed",
                        reason_code="manual_reject",
                    )
                    self.assertEqual(up_rej, 0)
                    self.assertEqual(spy_res.call_count, 0)

                # 3. Teaching a new couple ("Coline Morel & Tom Dupont") on ambig_coline_tom re-resolves ONLY
                #    matching Coline/Tom rows (ambig_coline_tom_2), skipping unrelated Zara & Quinn and Hanna & Mattias!
                with mock.patch.object(rui, "resolve_couple_tokens", wraps=rui.resolve_couple_tokens) as spy_res:
                    up_couple = _record_decision_and_learn(
                        conn,
                        repo_root=root,
                        proposal_key="ambig_coline_tom:people:whole",
                        action="revised",
                        review_status="complete",
                        revised_payload={
                            "global": {"people": ["coline_morel", "tom_dupont"]},
                            "new_stubs": [
                                {"collection": "people", "id": "coline_morel", "title": "Coline Morel"},
                                {"collection": "people", "id": "tom_dupont", "title": "Tom Dupont"},
                            ],
                            "review_status": {"people": "complete"},
                        },
                    )
                    self.assertEqual(up_couple, 1)
                    called_token_pairs = [tuple(c.args[0]) for c in spy_res.call_args_list]
                    self.assertEqual(called_token_pairs, [("Coline", "Tom")])
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
