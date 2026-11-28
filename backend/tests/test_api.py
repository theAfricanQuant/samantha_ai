"""End-to-end tests for REST API, SM-2 SRS scheduling, prompt builder, and Demo WebSocket bridge."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from samantha_lang.app import create_app
from samantha_lang.live_bridge import _append_transcript_chunk, _dedupe_repeated_caption
from samantha_lang.materials import split_german_phrases


def make_client(tmp_path: Path) -> TestClient:
    app = create_app(db_path=tmp_path / "test.db")
    return TestClient(app)


def test_health_and_profile_lifecycle(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["ok"] is True

    p = client.patch(
        "/api/profile",
        json={"learner_name": "Alex", "target_language": "de", "cefr_level": "B2", "voice_name": "Kore"},
    )
    assert p.status_code == 200
    data = p.json()
    assert data["learner_name"] == "Alex"
    assert data["target_language"] == "de"
    assert data["cefr_level"] == "B2"


def test_vocab_sm2_review_and_dedupe(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    v1 = client.post(
        "/api/vocab",
        json={
            "language": "de",
            "term": "Feierabend",
            "reading": "FY-er-ah-bent",
            "translation": "end of workday",
            "example": "Endlich Feierabend!",
            "tags": ["daily"],
        },
    ).json()
    assert v1["due"] is True
    assert v1["repetitions"] == 0

    # Dedupe case-insensitively
    v_dup = client.post(
        "/api/vocab",
        json={"language": "de", "term": "feierabend", "translation": "after-work relaxation"},
    ).json()
    assert v_dup["id"] == v1["id"]
    assert v_dup["translation"] == "after-work relaxation"

    # SM-2 review moves interval forward
    reviewed = client.post(f"/api/vocab/{v1['id']}/review", json={"rating": "good"}).json()
    assert reviewed["repetitions"] == 1
    assert reviewed["interval_days"] == 1.0
    assert reviewed["due"] is False

    # Rating "again" resets repetitions
    again = client.post(f"/api/vocab/{v1['id']}/review", json={"rating": "again"}).json()
    assert again["repetitions"] == 0


def test_scenarios_and_memories(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    scenarios = client.get("/api/scenarios").json()
    assert len(scenarios) >= 7

    created = client.post(
        "/api/scenarios",
        json={
            "title": "Berlin Bakery",
            "role": "Busy baker",
            "setting": "Early morning bakery",
            "goal": "Order pastries quickly",
        },
    ).json()
    assert created["is_builtin"] is False
    assert client.delete(f"/api/scenarios/{created['id']}").status_code == 200

    # Built-in cannot be deleted
    assert client.delete("/api/scenarios/free_talk").status_code == 404

    mem = client.post("/api/memories", json={"fact": "Preparing for a trip to Kyoto", "category": "goal"}).json()
    assert mem["fact"] == "Preparing for a trip to Kyoto"
    assert client.delete(f"/api/memories/{mem['id']}").status_code == 200


def test_demo_websocket_flow(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    client.patch("/api/profile", json={"target_language": "de", "drill_mode": "shadow_repeat"})

    with client.websocket_connect("/ws/live?mode=demo&scenario_id=cafe_order") as ws:
        ready = ws.receive_json()
        assert ready["type"] == "session_ready"
        assert ready["mode"] == "demo"
        assert ready["drill_mode"] == "shadow_repeat"

        # Greeting sequence emits a drill_prompt card + tutor opening
        opening_events = []
        for _ in range(5):
            ev = ws.receive_json()
            opening_events.append(ev)
            if ev.get("type") == "state" and ev.get("phase") == "listening":
                break
        assert any(e.get("type") == "surface" and e.get("kind") == "drill_prompt" for e in opening_events)

        # Ask to save vocab -> triggers SQLite write + vocab_saved surface
        ws.send_json({"type": "text", "text": "Save that phrase please"})
        events = []
        for _ in range(6):
            ev = ws.receive_json()
            events.append(ev)
            if ev.get("type") == "state" and ev.get("phase") == "listening":
                break
        assert any(e.get("type") == "surface" and e.get("kind") == "vocab_saved" for e in events)

        ws.send_json({"type": "end_session"})

    # Verify vocab and session were persisted
    assert len(client.get("/api/vocab?language=de").json()) == 1
    assert len(client.get("/api/sessions").json()) == 1


def test_german_material_ingestion_and_drills(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # Starter German A1–C1 materials are pre-seeded
    starters = client.get("/api/materials?language=de").json()
    assert len(starters) >= 3

    # Ingest pasted German text
    mat = client.post(
        "/api/materials/text",
        json={
            "title": "Wohnen in München",
            "content": (
                "Die Mieten in München steigen seit Jahren deutlich an. "
                "Deshalb suchen viele Berufstätige inzwischen Wohnungen im Umland. "
                "Mit der S-Bahn erreicht man das Zentrum trotzdem relativ schnell."
            ),
        },
    ).json()
    assert mat["language"] == "de"
    assert len(mat["sentences"]) == 3
    assert len(mat["key_terms"]) >= 3
    assert client.get("/api/profile").json()["active_material_id"] == mat["id"]

    # Ingest German SRT subtitles via file upload
    srt = b"1\n00:00:01,000 --> 00:00:03,000\nGuten Tag, wie geht es Ihnen heute?\n\n2\n00:00:04,000 --> 00:00:06,500\nMir geht es wunderbar, vielen Dank!\n"
    up = client.post(
        "/api/materials/upload",
        files={"file": ("folge1.srt", srt, "text/plain")},
        data={"cefr_level": "A2"},
    )
    assert up.status_code == 201
    up_data = up.json()
    assert up_data["source_type"] == "srt"
    assert up_data["cefr_level"] == "A2"
    assert len(up_data["sentences"]) == 2

    # Run a Grammar Transform drill on the uploaded German SRT in Demo Mode + test word retry surface
    with client.websocket_connect(
        f"/ws/live?mode=demo&material_id={up_data['id']}&drill_mode=grammar_transform"
    ) as ws:
        ready = ws.receive_json()
        assert ready["material_title"] == up_data["title"]
        assert ready["drill_mode"] == "grammar_transform"
        events = [ws.receive_json() for _ in range(4)]
        drill_cards = [e["data"] for e in events if e.get("type") == "surface" and e.get("kind") == "drill_prompt"]
        assert len(drill_cards) == 1
        assert "Guten Tag" in drill_cards[0]["german_cue"]

        # Trigger word pronunciation retry spotlight
        ws.send_json({"type": "text", "text": "pronunciation retry please"})
        retry_events = []
        for _ in range(6):
            ev = ws.receive_json()
            retry_events.append(ev)
            if ev.get("type") == "state" and ev.get("phase") == "listening":
                break
        assert any(e.get("type") == "surface" and e.get("kind") == "pronunciation_drill" for e in retry_events)
        ws.send_json({"type": "end_session"})

    assert client.delete(f"/api/materials/{up_data['id']}").status_code == 200


def test_caption_deduplication_and_spacing() -> None:
    replayed = (
        'Wunderbar! Jetzt machen wir weiter mit dem Rest von Satz zwei. '
        'Sag mir nach: "Man spart jeden Tag wertvolle Pendelzeit."'
        'Wunderbar! Jetzt machen wir weiter mit dem Rest von Satz zwei.'
    )
    deduped = _dedupe_repeated_caption(replayed)
    assert deduped.count("Wunderbar!") == 1
    assert "Pendelzeit." in deduped

    buf: list[str] = []
    _append_transcript_chunk(buf, "Schritt eins.")
    out = _append_transcript_chunk(buf, "Sprich nach.")
    assert out == "Schritt eins. Sprich nach."

    # Cumulative snapshot chunk replaces rather than doubling
    buf2: list[str] = []
    _append_transcript_chunk(buf2, "Hallo! ")
    out2 = _append_transcript_chunk(buf2, "Hallo! Wie geht es dir?")
    assert out2 == "Hallo! Wie geht es dir?"


def test_german_phrase_chunking_and_strictness(tmp_path: Path) -> None:
    long_sent = (
        "Der größte Vorteil liegt auf der Hand: "
        "Man spart jeden Tag wertvolle Pendelzeit und kann den Alltag flexibler gestalten."
    )
    phrases = split_german_phrases(long_sent)
    assert len(phrases) >= 3
    assert " ".join(phrases) == long_sent

    short_sent = "Zum Mitnehmen, bitte."
    assert split_german_phrases(short_sent) == [short_sent]

    # Never sever a German adjective ('großen') from its noun ('Kaffee')
    bakery_sent = "Ich hätte gern zwei Vollkornbrötchen, eine Brezel und einen großen Kaffee mit Hafermilch."
    bakery_phrases = split_german_phrases(bakery_sent)
    assert " ".join(bakery_phrases) == bakery_sent
    assert not any(p.endswith("großen") for p in bakery_phrases)

    client = make_client(tmp_path)
    updated = client.patch("/api/profile", json={"strictness": "strict", "chunked_drills": True}).json()
    assert updated["strictness"] == "strict"
    assert updated["chunked_drills"] is True

    mats = client.get("/api/materials?language=de").json()
    assert all("sentence_phrases" in m for m in mats)


def test_language_pair_laddering_de_to_fr(tmp_path: Path) -> None:
    client = make_client(tmp_path)
    # Ladder: switch Base Language = German (de), Target Language = French (fr)
    prof = client.patch(
        "/api/profile",
        json={"native_language": "de", "target_language": "fr"},
    ).json()
    assert prof["native_language"] == "de"
    assert prof["target_language"] == "fr"
    # Auto-selects the seeded French starter material AND syncs CEFR level to its graded level (A2)
    assert prof["active_material_id"] == "mat_fr_a2_boulangerie"
    assert prof["cefr_level"] == "A2"

    # Switching to a C1 German material auto-assigns C1 from the content
    c1_prof = client.patch(
        "/api/profile",
        json={"target_language": "de", "active_material_id": "mat_de_c1_ki_arbeit"},
    ).json()
    assert c1_prof["cefr_level"] == "C1"

    fr_mats = client.get("/api/materials?language=fr").json()
    assert len(fr_mats) >= 1
    assert "boulangerie" in fr_mats[0]["title"].lower()


def test_smart_target_language_filter_and_upload_limit(tmp_path: Path) -> None:
    from samantha_lang.materials import MAX_UPLOAD_MB, _parse_page_range, filter_target_language_text

    assert MAX_UPLOAD_MB >= 50
    assert _parse_page_range("1-3, 5", 10) == [0, 1, 2, 4]

    client = make_client(tmp_path)

    # 1. Purely English text mentioning "German" must be rejected when target is German
    eng_only = (
        "Welcome to our ultimate guide to learning German fast! "
        "In this article we explain how to study German every single day with simple tips. "
        "Click below to subscribe for more German lessons and vocabulary lists."
    )
    bad = client.post(
        "/api/materials/text",
        json={"title": "English blog about German", "content": eng_only, "language": "de"},
    )
    assert bad.status_code == 400
    detail_low = bad.json()["detail"].lower()
    assert "german" in detail_low or "english" in detail_low

    # 2. Mixed bilingual page extracts ONLY German lines and strips English explanations/translations
    mixed = (
        "Here are three super useful phrases for the German bakery:\n"
        "Guten Morgen! Was darf es heute sein? — Good morning! What can I get you today?\n"
        "Use this polite sentence whenever you order breakfast:\n"
        "Ich hätte gern zwei Vollkornbrötchen und einen großen Kaffee mit Hafermilch.\n"
        "Zum Mitnehmen, bitte. (To go, please.)\n"
        "Thanks for reading our blog! Subscribe for more free German tips."
    )
    res = filter_target_language_text(mixed, "de")
    assert res.kept_count == 3
    assert res.skipped_count >= 4
    assert "Good morning" not in res.cleaned_text
    assert "Subscribe" not in res.cleaned_text
    assert "Vollkornbrötchen" in res.cleaned_text

    ok = client.post(
        "/api/materials/text",
        json={"title": "Mixed Bakery Blog", "content": mixed, "language": "de"},
    )
    assert ok.status_code == 201
    created = ok.json()
    assert all("Subscribe" not in s and "Good morning" not in s for s in created["sentences"])
    assert any("Vollkornbrötchen" in s for s in created["sentences"])
    assert "filter_note" in created

    # 3. English headline prefix before ":" is stripped cleanly while genuine German colons stay intact
    prefixed = (
        "German A1 reading and listening practice: Trump plant neue Zölle für 14 Handelspartner\n"
        "Trump plant neue Zölle für 14 Handelspartner\n"
        "Der größte Vorteil liegt auf der Hand: Man spart jeden Tag wertvolle Pendelzeit."
    )
    res_pref = filter_target_language_text(prefixed, "de")
    assert "German A1 reading" not in res_pref.cleaned_text
    assert res_pref.cleaned_text.count("Trump plant neue Zölle für 14 Handelspartner") == 1
    assert "Der größte Vorteil liegt auf der Hand: Man spart jeden Tag wertvolle Pendelzeit." in res_pref.cleaned_text


def test_user_caption_hallucination_guard() -> None:
    from samantha_lang.live_bridge import _is_plausible_user_caption

    # Real German & English learner speech passes cleanly for EN -> DE
    assert _is_plausible_user_caption("Ich komme aus Recife.", "de", "en")
    assert _is_plausible_user_caption("Recife", "de", "en")
    assert _is_plausible_user_caption("Can you explain that in English?", "de", "en")
    assert _is_plausible_user_caption("vor 14 Handelspausen", "de", "en")

    # Known wrong-language ASR hallucinations (Portuguese, Turkish, Arabic, Cyrillic) are blocked for EN -> DE
    assert not _is_plausible_user_caption("A mim não me chamam para", "de", "en")
    assert not _is_plausible_user_caption("Allah versin. Freshmen zu Hause", "de", "en")
    assert not _is_plausible_user_caption("مرحبا بكم", "de", "en")
    assert not _is_plausible_user_caption("Привет мир", "de", "en")

    # Portuguese IS allowed when actually learning Portuguese
    assert _is_plausible_user_caption("A mim não me chamam para", "pt", "en")


def test_dictionary_lookup_and_flashcard_save(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # 1. Contextual dictionary lookup returns lemma, dictionary definition, pronunciation & context translation
    lookup = client.post(
        "/api/dictionary",
        json={
            "word": "zusätzlichen",
            "context": "Die Regierung schlägt 20 Prozent zusätzlichen Zoll vor.",
            "target_language": "German",
            "base_language": "English",
        },
    )
    assert lookup.status_code == 200
    entry = lookup.json()
    assert entry["word"] == "zusätzlichen"
    assert entry["translation"]
    assert entry["definition"]
    assert entry["context"] == "Die Regierung schlägt 20 Prozent zusätzlichen Zoll vor."

    # 2. Saving as a flashcard persists all dictionary + context fields and appears due in SM-2 deck
    saved = client.post(
        "/api/vocab",
        json={
            "language": "de",
            "term": entry["word"],
            "lemma": entry["lemma"],
            "part_of_speech": entry["part_of_speech"],
            "reading": entry["pronunciation"],
            "translation": entry["translation"],
            "definition": entry["definition"],
            "example": entry["context"],
            "context_translation": entry["context_translation"],
            "tags": [entry["grammar_note"]] if entry.get("grammar_note") else [],
        },
    )
    assert saved.status_code == 201
    card = saved.json()
    assert card["term"] == "zusätzlichen"
    assert card["definition"] == entry["definition"]
    assert card["lemma"] == entry["lemma"]
    assert card["due"] is True
    assert card["state"] == "new"
    assert card["next_intervals"] == {"again": "10m", "hard": "12h", "good": "1d", "easy": "4d"}


def test_book_shelf_chapter_detection_and_activation(tmp_path: Path) -> None:
    from samantha_lang.materials import _calibrate_chapter_pages

    # 1. Verify printed-vs-PDF page offset auto-calibration (e.g. printed p.19 -> PDF p.20)
    fake_pages = [""] * 45
    fake_pages[19] = "1. Hallo\nGuten Tag! Wie heißt du?"
    fake_pages[37] = "2. Die Dinge\nDas ist mein Buch."
    cal = _calibrate_chapter_pages(
        [
            {"title": "1. Hallo", "start_page": 19, "summary": "Greetings"},
            {"title": "2. Die Dinge", "start_page": 37, "summary": "Everyday objects"},
        ],
        fake_pages,
    )
    assert cal[0]["start_page"] == 20
    assert cal[0]["end_page"] == 37
    assert cal[1]["start_page"] == 38

    # 2. End-to-end Book upload -> chapter listing -> 1-click activate -> cached reopen -> delete
    client = make_client(tmp_path)
    filler_de = (
        "Guten Tag! Ich heiße Simon und ich studiere an der Universität in Berlin. "
        "Wie heißt du und woher kommst du? Ich komme aus Österreich und lerne gern Deutsch. "
    ) * 18
    ch2_de = (
        "Das ist mein Buch und das ist mein Kaffee. "
        "Wo ist der Schlüssel? Der Schlüssel liegt auf dem Tisch neben dem Fenster. "
    ) * 18
    book_md = (
        "Kapitel 1: Hallo\n\n"
        f"{filler_de}\n\n{filler_de}\n\n{filler_de}\n\n{filler_de}\n\n"
        "Kapitel 2: Die Dinge\n\n"
        f"{ch2_de}\n\n{ch2_de}\n"
    ).encode()

    up = client.post(
        "/api/books/upload",
        files={"file": ("bausteine_mini.md", book_md, "text/markdown")},
        data={"title": "Bausteine Mini", "language": "de"},
    )
    assert up.status_code == 201
    book = up.json()
    assert book["title"] == "Bausteine Mini"
    assert book["language"] == "de"
    assert book["studied_count"] == 0
    assert len(book["chapters"]) >= 2

    # Activate chapter 0 -> curates & links material, sets active_material_id
    act1 = client.post(f"/api/books/{book['id']}/chapters/0/activate")
    assert act1.status_code == 200
    d1 = act1.json()
    assert d1["cached"] is False
    assert d1["material"]["source_type"] == "book"
    assert len(d1["material"]["sentences"]) >= 1
    assert d1["book"]["studied_count"] == 1
    assert client.get("/api/profile").json()["active_material_id"] == d1["material"]["id"]

    # Re-activating chapter 0 returns the cached curated material immediately
    act2 = client.post(f"/api/books/{book['id']}/chapters/0/activate")
    assert act2.status_code == 200
    d2 = act2.json()
    assert d2["cached"] is True
    assert d2["material"]["id"] == d1["material"]["id"]

    # Delete book cleanly
    assert client.delete(f"/api/books/{book['id']}").status_code == 200
    assert client.get("/api/books?language=de").json() == []


def test_jev_decision_layer_fast_path_segment_selection_and_reject(tmp_path: Path) -> None:
    import json

    import httpx

    from samantha_lang.jev import JevClient
    from samantha_lang.materials import is_youtube_url, parse_vtt_entries

    # 1. Verify YouTube URL detection & rolling VTT caption deduplication
    assert is_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert is_youtube_url("https://youtu.be/abc123")
    assert not is_youtube_url("https://example.com/article")

    sample_vtt = (
        "WEBVTT\nKind: captions\nLanguage: de\n\n"
        "00:00:01.000 --> 00:00:03.000\n[Musik]\nHallo zusammen\n\n"
        "00:00:03.000 --> 00:00:05.000\nHallo zusammen und willkommen!\n\n"
        "00:00:06.000 --> 00:00:09.000\nHeute lernen wir Deutsch.\n"
    )
    entries = parse_vtt_entries(sample_vtt)
    assert len(entries) == 2
    assert entries[0][1] == "Hallo zusammen und willkommen!"
    assert entries[1][1] == "Heute lernen wir Deutsch."

    # 2. Mock TypeSafe Jev System-1 endpoint to verify triage, sponsor dropping, fast-path & rejection
    def _mock_jev_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        state = body["state"]
        questions = body["questions"]

        if "has_target_content" in questions:
            sample = str(state.get("sample_text", ""))
            if "ONLY_ENGLISH_SPAM" in sample:
                return httpx.Response(
                    200,
                    json={
                        "answers": {
                            "has_target_content": {"noul": 0.08},
                            "needs_chapter_slicing": {"noul": 0.05},
                            "needs_llm_cleanup": {"noul": 0.9},
                            "transform_recipe": {"choice": "reading_passage", "confidence": 0.9},
                            "cefr_level": {"score": 0.0},
                            "recommended_drill_mode": {"choice": "shadow_repeat", "confidence": 0.7},
                        }
                    },
                )
            return httpx.Response(
                200,
                json={
                    "answers": {
                        "has_target_content": {"noul": 0.96},
                        "needs_chapter_slicing": {"noul": 0.15},
                        "needs_llm_cleanup": {"noul": 0.12},
                        "transform_recipe": {"choice": "dialogue_shadow", "confidence": 0.91},
                        "cefr_level": {
                            "score": 1.02,
                            "legend": {"0": "A1", "1": "A2", "2": "B1", "3": "B2", "4": "C1", "5": "C2"},
                        },
                        "recommended_drill_mode": {"choice": "shadow_repeat", "confidence": 0.88},
                    }
                },
            )

        # Segment-level scoring: drop sponsor segments, keep German dialogue segments
        seg = str(state.get("segment", ""))
        is_sponsor = "SPONSOR_AD" in seg
        return httpx.Response(
            200,
            json={
                "answers": {
                    "is_junk_or_sponsor": {"noul": 0.95 if is_sponsor else 0.05},
                    "is_speakable": {"noul": 0.10 if is_sponsor else 0.94},
                    "pedagogical_value": {
                        "score": 0.2 if is_sponsor else 3.6,
                        "legend": {"0": "filler", "1": "low", "2": "moderate", "3": "high", "4": "essential"},
                    },
                    "learner_fit": {
                        "score": 0.3 if is_sponsor else 2.7,
                        "legend": {"0": "poor fit", "1": "okay", "2": "good fit", "3": "ideal match"},
                    },
                }
            },
        )

    jev = JevClient(
        api_key="test-jev-key",
        endpoint="https://api.typesafe.ai/v1/systemone",
        model="jev-latest",
        provider="typesafe",
        transport=httpx.MockTransport(_mock_jev_handler),
    )
    app = create_app(db_path=tmp_path / "jev.db", jev_client=jev)
    client = TestClient(app)

    # Health exposes active Jev System-1 status
    h = client.get("/api/health").json()
    assert h["jev_available"] is True
    assert h["jev_provider"] == "typesafe"
    assert h["jev_model"] == "jev-latest"

    # Early calibrated rejection (~200ms)
    rej = client.post(
        "/api/materials/text",
        json={"title": "Spam", "content": "ONLY_ENGLISH_SPAM click subscribe now for deals!", "language": "de"},
    )
    assert rej.status_code == 400
    assert "jev decision gate" in rej.json()["detail"].lower()

    # Multi-segment transcript: Jev drops SPONSOR_AD segments, keeps German lines & fast-paths with CEFR A2
    sponsor_block = "SPONSOR_AD Hey guys before we start, check out our VPN sponsor link below! " * 14
    de_block_1 = "Guten Morgen! Ich möchte gern einen Kaffee mit Hafermilch und ein Brötchen bestellen. " * 12
    de_block_2 = "Wie lange wohnst du schon in Berlin und wie gefällt dir das Viertel? " * 12
    de_block_3 = "Am Wochenende gehe ich oft im Park spazieren und treffe meine Freunde im Café. " * 12
    combined_transcript = f"{sponsor_block}\n\n{de_block_1}\n\n{sponsor_block}\n\n{de_block_2}\n\n{de_block_3}"

    res = client.post(
        "/api/materials/text",
        json={"title": "Berlin Vlog Transcript", "content": combined_transcript, "language": "de"},
    )
    assert res.status_code == 201
    mat = res.json()
    assert mat["cefr_level"] == "A2"
    assert "Jev System-1" in mat.get("filter_note", "")
    assert "fast-path" in mat.get("filter_note", "")
    assert all("SPONSOR_AD" not in s and "VPN" not in s for s in mat["sentences"])
    assert any("Hafermilch" in s or "Berlin" in s for s in mat["sentences"])
    # Uploading any lesson defaults Samantha into Guided Teaching mode
    assert client.get("/api/profile").json()["drill_mode"] == "teach_lesson"


def test_teach_first_default_and_stage_switching_prompt(tmp_path: Path) -> None:
    from samantha_lang.prompts import build_system_instruction

    client = make_client(tmp_path)
    prof = client.get("/api/profile").json()
    assert prof["drill_mode"] == "teach_lesson"

    prompt = build_system_instruction(
        profile=prof,
        scenario=client.get("/api/scenarios").json()[0],
        due_vocab=[],
        recent_corrections=[],
        memories=[],
        material=client.get("/api/materials?language=de").json()[0],
        drill_mode="teach_lesson",
    )
    assert "GUIDED LESSON TEACHING" in prompt
    assert "[STAGE: SHADOW]" in prompt
    assert "[STAGE: FLASHCARDS]" in prompt


def test_smart_unified_ingest_auto_routing(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    # 1. Short SRT file -> auto-routes to single lesson (kind == "material") & defaults to teach_lesson
    short_srt = (
        b"1\n00:00:01,000 --> 00:00:03,000\nGuten Morgen! Wie geht es dir heute?\n\n"
        b"2\n00:00:04,000 --> 00:00:06,000\nMir geht es sehr gut, danke!\n"
    )
    r1 = client.post(
        "/api/ingest/file",
        files={"file": ("clip.srt", short_srt, "text/plain")},
        data={"language": "de"},
    )
    assert r1.status_code == 201
    d1 = r1.json()
    assert d1["kind"] == "material"
    assert d1["material"]["source_type"] == "srt"
    assert client.get("/api/profile").json()["drill_mode"] == "teach_lesson"

    # 2. Long multi-chapter textbook (>22k chars) -> auto-routes to Books & Series shelf (kind == "book")
    ch1 = "Guten Tag! Ich heiße Simon und ich studiere in Berlin. Wie heißt du und woher kommst du? " * 140
    ch2 = "Das ist mein Buch und das ist mein Kaffee. Wo ist der Schlüssel neben dem Fenster? " * 140
    long_book = f"Kapitel 1: Hallo\n\n{ch1}\n\n{ch1}\n\nKapitel 2: Die Dinge\n\n{ch2}\n\n{ch2}\n".encode()
    r2 = client.post(
        "/api/ingest/file",
        files={"file": ("long_textbook.md", long_book, "text/markdown")},
        data={"title": "Long German Textbook", "language": "de"},
    )
    assert r2.status_code == 201
    d2 = r2.json()
    assert d2["kind"] == "book"
    assert d2["book"]["title"] == "Long German Textbook"
    assert len(d2["book"]["chapters"]) >= 2


def test_youtube_playlist_lazy_indexing_and_vtt_overlap_dedupe(tmp_path: Path, monkeypatch) -> None:
    from samantha_lang import app as app_mod
    from samantha_lang.materials import (
        _pick_youtube_caption_candidates,
        is_youtube_playlist_url,
        parse_vtt_entries,
    )

    # 1. URL playlist detection (includes PL... playlists, skips auto-mix RD... and plain videos)
    assert is_youtube_playlist_url("https://youtube.com/playlist?list=PLi0A8T9VHsWlq8uXSUNykxvCJnsubMZG8")
    assert is_youtube_playlist_url("https://www.youtube.com/watch?v=uBAnVYX9VeI&list=PLi0A8T9VHsWlq8uXSUNykxvCJnsubMZG8")
    assert not is_youtube_playlist_url("https://www.youtube.com/watch?v=Pb7N0IAGHvk&list=RDMM12345")
    assert not is_youtube_playlist_url("https://youtu.be/Pb7N0IAGHvk")

    # 2. Rolling VTT suffix/prefix word-overlap cleanup
    rolling_vtt = (
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:04.000\n"
        "In today's video we will learn the concept of relative sentences\n\n"
        "00:00:04.000 --> 00:00:08.000\n"
        "the concept of relative sentences in German for A2 learners.\n"
    )
    parsed = parse_vtt_entries(rolling_vtt)
    assert len(parsed) == 2
    assert parsed[1][1] == "in German for A2 learners."

    # 3. Single-track language-aware caption picker (EN-taught course vs DE-spoken vlog)
    en_course_meta = {
        "language": "en-US",
        "subtitles": {},
        "automatic_captions": {"en": [], "en-orig": [], "de": []},
    }
    en_cands = _pick_youtube_caption_candidates(en_course_meta, target_lang="de", base_lang="en")
    assert en_cands[0] == (True, "en")

    de_vlog_meta = {
        "language": "de",
        "subtitles": {},
        "automatic_captions": {"en": [], "de-orig": [], "de": []},
    }
    de_cands = _pick_youtube_caption_candidates(de_vlog_meta, target_lang="de", base_lang="en")
    assert de_cands[0] == (True, "de")

    # 4. End-to-end playlist indexing -> lazy on-demand episode fetch & SQLite caching
    async def fake_playlist(url: str, target_lang: str = "de", max_episodes: int = 60):
        return (
            "German A2 Course (Five Minute German)",
            ["", ""],
            [
                {
                    "index": 0,
                    "title": "1. Complete German A2 Course (11h)",
                    "start_page": 1,
                    "end_page": 1,
                    "summary": "10h 57m full compilation",
                    "video_id": "9Sj7UG6Klb8",
                    "video_url": "https://www.youtube.com/watch?v=9Sj7UG6Klb8",
                    "duration_s": 39441,
                    "is_compilation": True,
                    "material_id": "",
                },
                {
                    "index": 1,
                    "title": "2. Relativsatz and Relativpronomen",
                    "start_page": 2,
                    "end_page": 2,
                    "summary": "36 min · Transcript fetches on demand",
                    "video_id": "uBAnVYX9VeI",
                    "video_url": "https://www.youtube.com/watch?v=uBAnVYX9VeI",
                    "duration_s": 2155,
                    "is_compilation": False,
                    "material_id": "",
                },
            ],
        )

    fetch_calls: list[str] = []

    async def fake_youtube(url: str, target_lang: str = "de", base_lang: str = "en"):
        fetch_calls.append(url)
        transcript = (
            "Der Mann, der dort steht, ist mein Lehrer. "
            "Die Frau, die Deutsch spricht, wohnt in Berlin. "
            "Das Buch, das ich lese, ist sehr spannend."
        )
        return ("Relativsatz", transcript, [transcript], [])

    monkeypatch.setattr(app_mod, "extract_youtube_playlist", fake_playlist)
    monkeypatch.setattr(app_mod, "extract_from_youtube", fake_youtube)

    client = make_client(tmp_path)
    res = client.post(
        "/api/ingest/url",
        json={"url": "https://youtube.com/playlist?list=PLi0A8T9VHsWlq8uXSUNykxvCJnsubMZG8", "language": "de"},
    )
    assert res.status_code == 201
    payload = res.json()
    assert payload["kind"] == "book"
    book_id = payload["book"]["id"]
    assert len(payload["book"]["chapters"]) == 2
    assert fetch_calls == []  # Zero episode transcripts fetched at index time!

    # Activate episode 2 -> lazily fetches transcript once & curates
    act1 = client.post(f"/api/books/{book_id}/chapters/1/activate")
    assert act1.status_code == 200
    a1 = act1.json()
    assert a1["cached"] is False
    assert len(fetch_calls) == 1
    assert a1["material"]["source_type"] == "youtube"
    assert any("Lehrer" in s or "Berlin" in s for s in a1["material"]["sentences"])

    # Re-activating episode 2 returns immediately from cache without calling yt-dlp again
    act2 = client.post(f"/api/books/{book_id}/chapters/1/activate")
    assert act2.status_code == 200
    assert act2.json()["cached"] is True
    assert len(fetch_calls) == 1
