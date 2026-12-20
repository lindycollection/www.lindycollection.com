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

            # 2. Verify partnership graph resolved first_name_couple ('Pamela & Tadas') and marked team verify_empty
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
                "SELECT scope_kind, proposed_payload_json FROM proposals WHERE proposal_key = 'team_dark_stormy:people:whole'"
            ).fetchone()
            self.assertEqual(p_team["scope_kind"], "verify_empty")
            self.assertEqual(json.loads(p_team["proposed_payload_json"]), {"review_status": {"people": "complete"}})

            # 3. Human accepts first_name_couple + team_dark_stormy, and edits ambig_coline_tom -> live-upgrades ambig_coline_tom_2!
            _record_decision_and_learn(
                conn,
                repo_root=root,
                proposal_key="first_name_couple:people:whole",
                action="accepted",
                review_status="complete",
            )
            _record_decision_and_learn(
                conn,
                repo_root=root,
                proposal_key="team_dark_stormy:people:whole",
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
            self.assertEqual(fm_team["review_status"], {"people": "complete"})

            # 7. Simulate a second contributor cloning the repo without .tagging/workspace.sqlite3:
            #    status auto-rebuilds SQLite from _clips/*.md and scripts/tagging/data/*.yml!
            db_path_clone = root / ".tagging_clone" / "workspace.sqlite3"
            conn_clone = open_workspace_db(db_path_clone)
            sync_workspace(conn_clone, root)
            dash = get_status_dashboard(conn_clone, topic_filter="people")
            conn_clone.close()
            self.assertEqual(dash["topics"][0]["complete"], 3)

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


if __name__ == "__main__":
    unittest.main()
