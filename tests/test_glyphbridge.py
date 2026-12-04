"""Tests that run without downloading any model: backends and checker are faked."""

import json

import pytest
from fastapi.testclient import TestClient

import glyphbridge.engine as engine_mod
from glyphbridge import cli
from glyphbridge.backends import Backend, BackendUnavailable, ModelCache
from glyphbridge.engine import Engine, TranslationError
from glyphbridge.server import create_app


class FakeBackend(Backend):
    def __init__(self, name, table, prob=0.9, broken=False):
        self.name, self.table, self.prob, self.broken = name, table, prob, broken

    def supports(self, s, t):
        return (s, t) in self.table

    def translate(self, texts, s, t):
        if self.broken:
            raise BackendUnavailable("offline")
        return [(self.table[(s, t)].get(x, x.upper()), self.prob) for x in texts]


class FakeChecker:
    """Similarity = 1.0 unless the translation contains 'BAD'."""
    def __init__(self, enabled=True, threshold=0.75):
        self.enabled, self.threshold = enabled, threshold

    def similarity(self, sources, outs):
        if not self.enabled:
            return [None] * len(outs)
        return [0.3 if "BAD" in o else 0.95 for o in outs]

    def passes(self, s):
        return s is None or s >= self.threshold


OPUS = FakeBackend("opus", {
    ("tr", "en"): {"Merhaba dünya": "Hello world", "Nasılsın?": "How are you?", "Zor cümle": "BAD output"},
    ("en", "de"): {"Hello world": "Hallo Welt", "How are you?": "Wie geht es dir?"},
})
MADLAD = FakeBackend("madlad", {
    ("tr", "en"): {"Zor cümle": "Difficult sentence"},
    ("la", "tr"): {"Carpe diem": "Günü yakala"},
}, prob=0.8)


@pytest.fixture
def eng(monkeypatch):
    e = Engine(backends=[OPUS, MADLAD], checker=FakeChecker())
    monkeypatch.setattr(engine_mod, "_default", e)
    return e


def test_direct_translation(eng):
    r = eng.translate("Merhaba dünya", target="en", source="tr")
    assert r.translation == "Hello world" and r.model == "opus:tr-en"
    assert r.confidence == 0.95 and not r.flagged


def test_checker_sends_bad_sentence_to_next_backend(eng):
    r = eng.translate("Zor cümle", target="en", source="tr")
    assert r.translation == "Difficult sentence"
    assert r.model == "madlad:tr-en"
    assert r.attempts == ["opus:tr-en", "madlad:tr-en"]


def test_flagged_when_no_backend_passes(monkeypatch):
    e = Engine(backends=[OPUS], checker=FakeChecker())
    r = e.translate("Zor cümle", target="en", source="tr")
    assert r.flagged and r.translation == "BAD output"


def test_rare_language_goes_to_madlad(eng):
    r = eng.translate("Carpe diem", target="tr", source="la")
    assert r.translation == "Günü yakala" and r.model.startswith("madlad")


def test_pivot_through_english(eng):
    r = eng.translate("Merhaba dünya", target="de", source="tr")
    assert r.translation == "Hallo Welt"
    assert "->" in r.model


def test_without_checker_uses_model_probability():
    e = Engine(backends=[OPUS], checker=FakeChecker(enabled=False))
    r = e.translate("Merhaba dünya", target="en", source="tr")
    assert r.confidence == 0.9 and r.similarity is None


def test_unavailable_backend_is_skipped():
    broken = FakeBackend("gemma", {("tr", "en"): {}}, broken=True)
    e = Engine(backends=[broken, OPUS], checker=FakeChecker())
    assert e.translate("Merhaba dünya", target="en", source="tr").model == "opus:tr-en"


def test_same_language_and_unsupported(eng):
    assert eng.translate("Selam", target="tr", source="tr").translation == "Selam"
    with pytest.raises(TranslationError):
        eng.translate("x", target="ja", source="fr")


def test_auto_detect(eng, monkeypatch):
    monkeypatch.setattr(engine_mod.lid, "detect", lambda text: "tr")
    assert eng.translate("Merhaba dünya", target="en").source == "tr"


LONG_TR = "Bugün hava çok güzel ve parkta yürüyüş yaptık."
LONG_LA = "Gallia est omnis divisa in partes tres quarum unam."


def _fake_lid(text):
    # Whole-document detection sees mostly Turkish; per-segment detection sees the truth.
    if text == LONG_LA:
        return "la"
    return "tr"


def test_mixed_language_document_detected_per_segment(monkeypatch):
    calls = []
    monkeypatch.setattr(engine_mod.lid, "detect", lambda t: calls.append(t) or _fake_lid(t))
    back = FakeBackend("m", {("tr", "en"): {LONG_TR: "Nice weather."}, ("la", "en"): {LONG_LA: "All Gaul."}})
    e = Engine(backends=[back], checker=FakeChecker())
    rs = e.translate_batch([LONG_TR, LONG_LA, LONG_TR], target="en")
    assert [r.source for r in rs] == ["tr", "la", "tr"]
    assert [r.translation for r in rs] == ["Nice weather.", "All Gaul.", "Nice weather."]


def test_short_segment_takes_document_language(monkeypatch):
    seen = []

    def lid(text):
        seen.append(text)
        return None if text == "OK" else "tr"
    monkeypatch.setattr(engine_mod.lid, "detect", lid)
    assert engine_mod.detect_each([LONG_TR, "OK"]) == ["tr", "tr"]
    assert "OK" not in seen  # too short to detect on its own; whole-input language is used


def test_segment_in_target_language_is_left_as_is(monkeypatch):
    long_en = "The weather is lovely today and we walked in the park."
    monkeypatch.setattr(engine_mod.lid, "detect", lambda t: "en" if t == long_en else "tr")
    back = FakeBackend("m", {("tr", "en"): {LONG_TR: "Nice weather."}})
    rs = Engine(backends=[back], checker=FakeChecker()).translate_batch([LONG_TR, long_en], target="en")
    assert rs[1].translation == long_en and rs[1].model == "identity"


def test_model_cache_respects_ram_budget():
    cache = ModelCache(budget_mb=1000, max_models=5)
    cache.get("a", lambda: "A", 600)
    cache.get("b", lambda: "B", 300)
    assert list(cache._items) == ["a", "b"]
    cache.get("c", lambda: "C", 600)          # a must go to make room
    assert list(cache._items) == ["b", "c"] and cache.used_mb == 900
    cache.get("big", lambda: "BIG", 5000)     # alone over budget: allowed, others unloaded
    assert list(cache._items) == ["big"]


def test_cards_cli_lists_cards(monkeypatch, capsys):
    from glyphbridge import cards
    monkeypatch.setattr(cards, "_cached_repos", lambda: {"google/madlad400-3b-mt", "Helsinki-NLP/opus-mt-tc-big-en-tr"})
    monkeypatch.setenv("GLYPHBRIDGE_RAM_BUDGET_MB", "4000")
    assert cli.main(["cards"]) == 0
    out = capsys.readouterr().out
    assert "[\u2713] madlad" in out and "[ ] gemma" in out and "opus:en-tr" in out


def test_card_resolution():
    from glyphbridge import cards
    assert cards.resolve("opus:tr-en").repo == "Helsinki-NLP/opus-mt-tc-big-tr-en"
    with pytest.raises(KeyError):
        cards.resolve("nope")


def test_package_level_translate(eng):
    import glyphbridge
    assert glyphbridge.translate("Merhaba dünya", to="en", source="tr").translation == "Hello world"


def test_api(eng):
    client = TestClient(create_app(engine=eng, api_key=""))
    res = client.post("/v1/translate", json={"text": "Merhaba dünya", "source": "tr", "target": "en"})
    assert res.status_code == 200 and res.json()["translation"] == "Hello world"
    res = client.post("/v1/translate", json={"texts": ["Merhaba dünya", "Nasılsın?"], "source": "tr", "target": "en"})
    assert [r["translation"] for r in res.json()["results"]] == ["Hello world", "How are you?"]


def test_api_key_required(eng):
    client = TestClient(create_app(engine=eng, api_key="s3cret"))
    body = {"text": "Merhaba dünya", "source": "tr", "target": "en"}
    assert client.post("/v1/translate", json=body).status_code == 401
    assert client.post("/v1/translate", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.post("/v1/translate", json=body, headers={"Authorization": "Bearer s3cret"}).status_code == 200
    assert client.post("/v1/translate", json=body, headers={"X-API-Key": "s3cret"}).status_code == 200
    assert client.get("/v1/health").json()["auth"] is True


def test_api_errors(eng):
    client = TestClient(create_app(engine=eng, api_key=""))
    assert client.post("/v1/translate", json={"target": "en"}).status_code == 422
    assert client.post("/v1/translate", json={"text": "x", "source": "fr", "target": "ja"}).status_code == 400


def test_cli_keeps_paragraphs_and_warns(eng, tmp_path, capsys):
    f = tmp_path / "in.txt"
    f.write_text("Merhaba dünya\n\nNasılsın?", encoding="utf-8")
    assert cli.main(["translate", "--file", str(f), "--from", "tr", "--to", "en"]) == 0
    assert capsys.readouterr().out.strip() == "Hello world\n\nHow are you?"


def test_cli_flags_low_confidence(capsys, monkeypatch):
    e = Engine(backends=[OPUS], checker=FakeChecker())
    monkeypatch.setattr(engine_mod, "_default", e)
    assert cli.main(["translate", "Zor cümle", "--from", "tr", "--to", "en"]) == 0
    assert "⚠" in capsys.readouterr().err


def test_cli_json(eng, capsys):
    assert cli.main(["translate", "Merhaba", "dünya", "--from", "tr", "--to", "en", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["translation"] == "Hello world"


def test_cli_serve_refuses_public_without_key(monkeypatch):
    monkeypatch.delenv("GLYPHBRIDGE_API_KEY", raising=False)
    assert cli.main(["serve", "--host", "0.0.0.0"]) == 2


def test_docx_translation_keeps_structure(eng, tmp_path):
    docx = pytest.importorskip("docx")
    from glyphbridge.documents import translate_file
    src = tmp_path / "in.docx"
    d = docx.Document()
    d.add_heading("Merhaba dünya", level=1)
    d.add_paragraph("")
    table = d.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "Nasılsın?"
    d.save(src)
    out, results = translate_file(str(src), target="en", source="tr")
    assert out.endswith("in.en.docx") and len(results) == 2
    back = docx.Document(out)
    assert back.paragraphs[0].text == "Hello world"
    assert back.paragraphs[0].style.name.startswith("Heading")
    assert back.tables[0].cell(0, 0).text == "How are you?"


def test_text_file_with_output(eng, tmp_path, capsys):
    src = tmp_path / "a.txt"
    src.write_text("Merhaba dünya\n\nNasılsın?", encoding="utf-8")
    dst = tmp_path / "b.txt"
    assert cli.main(["translate", "--file", str(src), "--from", "tr", "--to", "en", "-o", str(dst)]) == 0
    assert dst.read_text(encoding="utf-8") == "Hello world\n\nHow are you?"
    assert "2 segments" in capsys.readouterr().out


def test_image_ocr_path(eng, tmp_path, monkeypatch):
    from glyphbridge import documents
    monkeypatch.setattr(documents, "ocr_regions", lambda path, source="auto": [
        {"text": "Merhaba dünya", "box": (10, 5, 200, 30), "ocr_confidence": 0.91},
        {"text": "Nasılsın?", "box": (10, 40, 120, 60), "ocr_confidence": 0.42}])
    img = tmp_path / "photo.png"
    img.write_bytes(b"")
    out, results = documents.translate_file(str(img), target="en", source="tr")
    assert out.endswith("photo.en.txt")
    assert open(out, encoding="utf-8").read().startswith("Hello world")
    assert [r.ocr_confidence for r in results] == [0.91, 0.42]
    # A sure translation of an unsure OCR line still needs a person to look at it.
    assert [r.expert_review_required for r in results] == [False, True]
    assert results[0].box == (10, 5, 200, 30) and results[0].to_dict()["box"] == (10, 5, 200, 30)
    assert documents.RETAKE_HINT in results[1].issues and documents.RETAKE_HINT not in results[0].issues


def test_ocr_lines_groups_words_and_averages_confidence(monkeypatch):
    import sys
    import types
    from glyphbridge import documents
    data = {"text": ["Merhaba", "dünya", "", "Nasılsın?"], "conf": [90, 80, -1, -1],
            "block_num": [1, 1, 1, 1], "par_num": [1, 1, 1, 1], "line_num": [1, 1, 1, 2],
            "left": [10, 80, 0, 12], "top": [5, 6, 0, 40], "width": [60, 50, 0, 90], "height": [20, 22, 0, 18]}
    fake = types.SimpleNamespace(image_to_data=lambda img, lang, output_type: data,
                                 get_languages=lambda config="": ["tur"], Output=types.SimpleNamespace(DICT="dict"))
    pil = types.ModuleType("PIL")
    pil.Image = types.SimpleNamespace(open=lambda p: object())
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    monkeypatch.setitem(sys.modules, "PIL", pil)
    assert documents.ocr_lines("x.png", "tr") == [("Merhaba dünya", 0.85), ("Nasılsın?", None)]
    assert [g["box"] for g in documents.ocr_regions("x.png", "tr")] == [(10, 5, 130, 28), (12, 40, 102, 58)]


def test_separate_confidence_fields(eng):
    r = eng.translate("Merhaba dünya", target="en", source="tr")
    d = r.to_dict()
    assert d["detected_script"] == "Latn"
    assert d["translation_confidence"] == 0.9 and d["similarity"] == 0.95
    assert d["ocr_confidence"] is None and d["consistency_issues"] == []
    assert d["expert_review_required"] is False


def test_flagged_result_requires_expert_review(monkeypatch):
    e = Engine(backends=[OPUS], checker=FakeChecker())
    r = e.translate("Zor cümle", target="en", source="tr")
    assert r.flagged and r.expert_review_required


def test_low_probability_without_checker_requires_review():
    low = FakeBackend("opus", {("tr", "en"): {"Merhaba dünya": "Hello world"}}, prob=0.3)
    r = Engine(backends=[low], checker=FakeChecker(enabled=False)).translate("Merhaba dünya", target="en", source="tr")
    assert r.translation_confidence == 0.3 and r.expert_review_required


def test_detect_script():
    from glyphbridge.engine import detect_script
    assert detect_script("Hello") == "Latn"
    assert detect_script("مرحبا") == "Arab"
    assert detect_script("Привет") == "Cyrl"
    assert detect_script("你好") == "Hani"
    assert detect_script("𓀀𓀁") == "Egyp"
    assert detect_script("𒀀𒀁") == "Xsux"
    assert detect_script("123 !") is None


def test_audio_translation(eng, tmp_path, monkeypatch, capsys):
    from glyphbridge import speech
    monkeypatch.setattr(speech, "transcribe", lambda path, source="auto": "Nasılsın? Nasılsın?")
    spoken = {}
    monkeypatch.setattr(speech, "speak", lambda text, lang, out: spoken.update(text=text, lang=lang, out=out) or out)
    audio = tmp_path / "talk.wav"
    audio.write_bytes(b"")
    assert cli.main(["translate", "--file", str(audio), "--from", "tr", "--to", "en", "--speak"]) == 0
    out = (tmp_path / "talk.en.txt").read_text(encoding="utf-8")
    assert "How are you? How are you?" in out and "Nasılsın? Nasılsın?" in out
    assert spoken["lang"] == "en" and spoken["out"].endswith("talk.en.wav")


def test_sentence_split():
    from glyphbridge.speech import _split_sentences
    assert _split_sentences("Bir. İki? Üç") == ["Bir.", " İki?", " Üç"]


def test_listen_translates_each_chunk(eng, monkeypatch):
    from glyphbridge import speech
    heard = {"a.wav": "Merhaba dünya", "b.wav": "", "c.wav": "Nasılsın?"}
    monkeypatch.setattr(speech, "transcribe", lambda path, source="auto": heard[path])
    lines = []
    n = speech.listen(target="en", source="tr", chunks=["a.wav", "b.wav", "c.wav"], emit=lines.append)
    assert n == 2
    assert "Hello world" in lines[0] and "How are you?" in lines[1]


def test_openai_compatible_endpoint(eng):
    client = TestClient(create_app(engine=eng, api_key="k"))
    h = {"Authorization": "Bearer k"}
    models = client.get("/v1/models", headers=h).json()["data"]
    assert {"id": "glyphbridge-en", "object": "model", "owned_by": "glyphbridge"} in models
    body = {"model": "glyphbridge-en", "source": "tr",
            "messages": [{"role": "system", "content": "translate"},
                         {"role": "user", "content": [{"type": "text", "text": "Merhaba dünya"}]}]}
    res = client.post("/v1/chat/completions", json=body, headers=h)
    assert res.status_code == 200
    data = res.json()
    assert data["object"] == "chat.completion"
    assert data["choices"][0]["message"] == {"role": "assistant", "content": "Hello world"}
    assert client.post("/v1/chat/completions", json=body).status_code == 401
    bad = dict(body, model="gpt-4o")
    assert client.post("/v1/chat/completions", json=bad, headers=h).status_code == 400


def test_unknown_probability_is_none_without_checker():
    nop = FakeBackend("gemma-q4", {("tr", "en"): {"Merhaba dünya": "Hello world"}}, prob=None)
    r = Engine(backends=[nop], checker=FakeChecker(enabled=False)).translate("Merhaba dünya", "en", "tr")
    assert r.translation == "Hello world" and r.confidence is None


def test_gemma_prompt_format():
    from glyphbridge.backends import gemma_prompt
    p = gemma_prompt("Merhaba", "tr", "en")
    assert p.startswith("<start_of_turn>user\n") and p.endswith("<start_of_turn>model\n")
    assert "Turkish (tr) to English (en)" in p and "Merhaba" in p


def test_small_cards_are_default_order(monkeypatch):
    from glyphbridge.backends import default_backends
    monkeypatch.delenv("GLYPHBRIDGE_BACKENDS", raising=False)
    assert [b.name for b in default_backends()] == ["hymt2-q4", "opus", "gemma-q4", "gemma", "opus-group", "madlad-int8", "madlad-q4", "madlad"]


def test_rate_limit(eng):
    client = TestClient(create_app(engine=eng, api_key="", rate_limit=2))
    body = {"text": "Merhaba dünya", "source": "tr", "target": "en"}
    assert client.post("/v1/translate", json=body).status_code == 200
    assert client.post("/v1/translate", json=body).status_code == 200
    res = client.post("/v1/translate", json=body)
    assert res.status_code == 429 and int(res.headers["Retry-After"]) > 0
    assert client.get("/v1/health").status_code == 200   # health is never limited


def test_rate_limit_with_api_key_is_shared_across_client_ips(eng):
    import inspect
    if "client" not in inspect.signature(TestClient.__init__).parameters:
        pytest.skip("this Starlette TestClient cannot set the client IP")
    app = create_app(engine=eng, api_key="shared-secret", rate_limit=1)
    client_a = TestClient(app, client=("192.0.2.1", 1234))
    client_b = TestClient(app, client=("192.0.2.2", 1234))
    body = {"text": "Merhaba dünya", "source": "tr", "target": "en"}
    headers = {"Authorization": "Bearer shared-secret"}

    assert client_a.post("/v1/translate", json=body, headers=headers).status_code == 200
    # The configured key is the rate-limit identity, so changing IP cannot reset its quota.
    assert client_b.post("/v1/translate", json=body, headers=headers).status_code == 429


def test_router_prefers_quality_and_respects_ram(monkeypatch):
    fast = FakeBackend("opus", {("tr", "en"): {"Merhaba dünya": "fast"}})
    good = FakeBackend("gemma-q4", {("tr", "en"): {"Merhaba dünya": "good"}})
    huge = FakeBackend("madlad", {("tr", "en"): {"Merhaba dünya": "huge"}})
    fast.ram_mb, good.ram_mb, huge.ram_mb = 600, 3500, 6500
    e = Engine(backends=[fast, good, huge], checker=FakeChecker())
    monkeypatch.setenv("GLYPHBRIDGE_RAM_BUDGET_MB", "4000")
    monkeypatch.delenv("GLYPHBRIDGE_PREFER", raising=False)
    assert [b.name for b in e._ordered()] == ["opus", "gemma-q4", "madlad"]
    monkeypatch.setenv("GLYPHBRIDGE_PREFER", "quality")
    assert e.translate("Merhaba dünya", "en", "tr").translation == "good"
    monkeypatch.setenv("GLYPHBRIDGE_RAM_BUDGET_MB", "3000")   # gemma no longer fits
    assert [b.name for b in e._ordered()] == ["opus", "gemma-q4", "madlad"]  # both big cards go last


def test_result_cache_translates_repeats_once():
    calls = []

    class Counting(FakeBackend):
        def translate(self, texts, s, t):
            calls.append(list(texts))
            return super().translate(texts, s, t)

    e = Engine(backends=[Counting("opus", OPUS.table)], checker=FakeChecker())
    out = e.translate_batch(["Merhaba dünya", "Nasılsın?", "Merhaba dünya"], target="en", source="tr")
    assert [r.translation for r in out] == ["Hello world", "How are you?", "Hello world"]
    assert calls == [["Merhaba dünya", "Nasılsın?"]]          # the repeat was not translated again
    e.translate_batch(["Nasılsın?"], target="en", source="tr")
    assert len(calls) == 1                                       # served from the cache


def test_consistency_catches_numbers_and_names():
    from glyphbridge.checker import consistency
    assert consistency("Toplantı 14:30'da, 1.500 kişi.", "The meeting is at 14:30, 1,500 people.") == []
    assert consistency("Fiyat 250 lira.", "The price is 25 lira.") == ["number 250 missing"]
    assert consistency("Dün Ahmet'in evine gittik.", "Yesterday we went to Ahmet's house.") == []
    assert consistency("Dün Ahmet'in evine gittik.", "Yesterday we went to his house.") == ["name Ahmet missing"]
    assert consistency("Москва большая.", "Moscow is big.") == []          # different scripts: names skipped


def test_engine_flags_wrong_number_even_with_high_similarity():
    wrong = FakeBackend("opus", {("tr", "en"): {"250 lira": "25 lira"}})
    right = FakeBackend("madlad", {("tr", "en"): {"250 lira": "250 lira"}})
    r = Engine(backends=[wrong, right], checker=FakeChecker()).translate("250 lira", "en", "tr")
    assert r.translation == "250 lira" and not r.flagged and r.model == "madlad:tr-en"
    r = Engine(backends=[wrong], checker=FakeChecker()).translate("250 lira", "en", "tr")
    assert r.flagged and r.issues == ["number 250 missing"]


def test_all_non_opus_cards_are_pinned():
    from glyphbridge.cards import CARDS
    for card in CARDS.values():
        assert card.revision and len(card.revision) == 40, card.id


def test_card_licenses_allow_free_commercial_use():
    """Default cards must be usable commercially; opt-in cards may carry model terms."""
    from glyphbridge.cards import CARDS
    open_licenses = {"Apache-2.0", "MIT", "CC-BY-4.0", "BSD-3-Clause"}
    opt_in = {"gemma", "gemma-q4"}        # Gemma terms: allow commercial use with a use policy
    for card in CARDS.values():
        assert card.license in open_licenses or card.id in opt_in, (card.id, card.license)
        assert "NC" not in card.license and "GPL" not in card.license, card.id


def test_cache_key_includes_models_and_settings(monkeypatch):
    calls = []

    class Counting(FakeBackend):
        def translate(self, texts, s, t):
            calls.append(self.name)
            return super().translate(texts, s, t)

    e = Engine(backends=[Counting("opus", OPUS.table)], checker=FakeChecker())
    e.translate("Merhaba dünya", "en", "tr")
    e.translate("  Merhaba   dünya ", "en", "tr")            # same text after normalization
    assert calls == ["opus"]
    monkeypatch.setenv("GLYPHBRIDGE_PREFER", "quality")      # setting changed -> not reused
    e.translate("Merhaba dünya", "en", "tr")
    assert calls == ["opus", "opus"]
    e.backends = [Counting("gemma-q4", OPUS.table)]           # different model -> not reused
    assert e.translate("Merhaba dünya", "en", "tr").model == "gemma-q4:tr-en"


def test_checksum_verification(tmp_path, monkeypatch):
    import hashlib
    import sys
    import types
    from glyphbridge import cards
    f = tmp_path / "model.bin"
    f.write_bytes(b"weights")
    good = hashlib.sha256(b"weights").hexdigest()
    fake_hub = types.SimpleNamespace(hf_hub_download=lambda repo, name, revision=None: str(f))
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)
    card = cards.Card("t", "test", "x/y", 1, "1", "MIT", revision="0" * 40, sha256=(("model.bin", good),))
    monkeypatch.setitem(cards.CARDS, "t", card)
    assert cards.verify("t") == ["model.bin"]
    monkeypatch.setitem(cards.CARDS, "t", cards.Card("t", "test", "x/y", 1, "1", "MIT", revision="0" * 40,
                                                     sha256=(("model.bin", "0" * 64),)))
    with pytest.raises(cards.ChecksumError):
        cards.verify("t")


def test_community_cards_have_checksums():
    from glyphbridge.cards import CARDS
    for cid in ("madlad-int8", "gemma-q4", "lid"):
        assert CARDS[cid].sha256 and all(len(h) == 64 for _, h in CARDS[cid].sha256), cid


def test_golden_script_reports_categories(tmp_path, monkeypatch):
    import importlib.util
    import json
    pytest.importorskip("sacrebleu")
    v1 = tmp_path / "v1"
    v1.mkdir()
    (v1 / "tr-en.tsv").write_text("# header\nnames\tAhmet geldi.\tAhmet came.\n"
                                  "numbers\t3 elma\t3 apples\n", encoding="utf-8")
    spec = importlib.util.spec_from_file_location("golden", "scripts/golden.py")
    golden = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(golden)
    import glyphbridge.engine as eng
    answers = {"Ahmet geldi.": "Ahmet came.", "3 elma": "three apples"}

    class FakeEngine:
        def translate_batch(self, texts, target, source=None):
            return [eng.TranslationResult(answers[t], source, target, None, "fake") for t in texts]

    monkeypatch.setattr(eng, "Engine", FakeEngine)
    out = tmp_path / "r.json"
    assert golden.main([str(v1 / "tr-en.tsv") + ":0", "--json", str(out)]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["version"] == "golden-v1"
    cats = report["files"]["tr-en"]["categories"]
    assert set(cats) == {"names", "numbers"} and cats["names"]["chrf"] == 100.0
    assert golden.main([str(v1 / "tr-en.tsv") + ":99"]) == 1


def test_default_router_order_is_locked(monkeypatch):
    # The fixed order is a documented contract (CONTRIBUTING: "How cards are chosen").
    # Change it only together with benchmark numbers.
    from glyphbridge.backends import ModelCache, default_backends, names
    monkeypatch.delenv("GLYPHBRIDGE_BACKENDS", raising=False)
    assert names(default_backends(ModelCache(budget_mb=1))) == ["hymt2-q4", "opus", "gemma-q4", "gemma", "opus-group", "madlad-int8", "madlad-q4", "madlad"]


def test_madlad_int8_calls_ctranslate2_with_valid_arguments():
    # Mirrors the keyword arguments ctranslate2.Translator.translate_batch accepts, so an
    # unknown argument (like the old normalize_scores) fails here and not only in CI.
    from glyphbridge.backends import MadladInt8Backend, ModelCache

    class Hyp:
        hypotheses = [["\u2581Hello"]]
        scores = [-0.1]

    class FakeTranslator:
        def translate_batch(self, source, target_prefix=None, *, max_batch_size=0, beam_size=2,
                            max_decoding_length=256, return_scores=False, length_penalty=1,
                            num_hypotheses=1, max_input_length=1024):
            return [Hyp() for _ in source]

    class FakeSP:
        def encode(self, text, out_type=str):
            return text.split()

        def decode(self, pieces):
            return "".join(pieces).replace("\u2581", " ").strip()

    b = MadladInt8Backend(ModelCache(budget_mb=100000))
    b._load = lambda: (FakeTranslator(), FakeSP())
    (text, p), = b.translate(["Merhaba"], "tr", "en")
    assert text == "Hello" and 0 < p <= 1


def test_madlad_int8_stays_on_cpu_on_rtx50(monkeypatch):
    from glyphbridge import backends
    monkeypatch.delenv("GLYPHBRIDGE_CT2_DEVICE", raising=False)
    monkeypatch.setattr(backends, "_gpu_compute_major", lambda: 12)
    assert backends.MadladInt8Backend(backends.ModelCache(budget_mb=1), device="cuda").device == "cpu"
    monkeypatch.setattr(backends, "_gpu_compute_major", lambda: 8)
    assert backends.MadladInt8Backend(backends.ModelCache(budget_mb=1), device="cuda").device == "cuda"
    assert backends.MadladInt8Backend(backends.ModelCache(budget_mb=1), device="cpu").device == "cpu"
    monkeypatch.setenv("GLYPHBRIDGE_CT2_DEVICE", "cuda")
    monkeypatch.setattr(backends, "_gpu_compute_major", lambda: 12)
    assert backends.MadladInt8Backend(backends.ModelCache(budget_mb=1), device="cuda").device == "cuda"


def test_consistency_accepts_exonyms_and_accents_but_catches_dropped_names():
    from glyphbridge.checker import consistency
    # False alarms seen in the golden-v1 CI run.
    assert consistency("Ahmet'in kız kardeşi İstanbul'da yaşıyor.", "Ahmet's sister lives in Istanbul.") == []
    assert consistency("Ankara, Türkiye'nin başkentidir.", "Ankara is the capital of Turkey.") == []
    assert consistency("Please call me before Friday.", "Lütfen cumadan önce beni ara.") == []
    # Real problems are still caught.
    assert consistency("Elif yarın Londra'ya uçacak.", "Elif will fly to Paris tomorrow.") == ["name Londra missing"]
    assert consistency("Yesterday Maria was in Berlin.", "Dün Anna Berlin'deydi.") == ["name Maria missing"]


def test_backend_that_crashes_in_supports_is_skipped():
    class Exploding(FakeBackend):
        def supports(self, s, t):
            raise RuntimeError("cache scan failed")

    e = Engine(backends=[Exploding("bad", {}), OPUS], checker=FakeChecker())
    r = e.translate("Merhaba dünya", target="en", source="tr")
    assert r.translation == "Hello world" and r.model == "opus:tr-en"


def test_opus_offline_only_considers_installed_pairs(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.setenv("GLYPHBRIDGE_OFFLINE", "1")
    monkeypatch.setattr(bk, "_cached_repos", lambda: {"Helsinki-NLP/opus-mt-tr-en"})
    monkeypatch.setattr(bk, "has_transformers", lambda: True)  # CI unit tests run without PyTorch
    tried = []
    b = bk.OpusBackend(bk.ModelCache(budget_mb=100000))
    b._load_named = lambda name: tried.append(name) or ("tok", "model")
    assert b.supports("tr", "en") and tried == []  # answered without loading
    assert b._model_for("tr", "en")[0] == "Helsinki-NLP/opus-mt-tr-en" and tried == ["Helsinki-NLP/opus-mt-tr-en"]
    tried.clear()
    assert not b.supports("la", "en") and tried == []


def test_opus_supports_never_loads_a_model(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.delenv("GLYPHBRIDGE_OFFLINE", raising=False)
    monkeypatch.setattr(bk, "_cached_repos", lambda: set())
    hub = {"Helsinki-NLP/opus-mt-tc-big-en-tr", "Helsinki-NLP/opus-mt-de-en"}
    asked = []
    monkeypatch.setattr(bk, "repo_exists", lambda n: asked.append(n) or n in hub)
    monkeypatch.setattr(bk, "has_transformers", lambda: True)
    b = bk.OpusBackend(bk.ModelCache(budget_mb=100000))
    b._load_named = lambda name: pytest.fail("supports() must not load " + name)
    assert b.supports("en", "tr") and b.supports("de", "en")
    assert not b.supports("xx", "en")
    assert "Helsinki-NLP/opus-mt-tc-big-de-en" in asked  # tc-big tried first, then the base model


def test_opus_supports_skips_models_that_failed_to_load(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.setattr(bk, "_cached_repos", lambda: {"Helsinki-NLP/opus-mt-tr-en"})
    cache = bk.ModelCache(budget_mb=100000)
    b = bk.OpusBackend(cache)

    def boom():
        raise bk.BackendUnavailable("corrupt")
    cache.get("Helsinki-NLP/opus-mt-tr-en", boom)
    monkeypatch.setattr(bk, "repo_exists", lambda n: False)
    assert not b.supports("tr", "en")


def test_opus_unsupported_without_pytorch_extra(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.setattr(bk, "has_transformers", lambda: False)
    monkeypatch.setattr(bk, "_cached_repos", lambda: {"Helsinki-NLP/opus-mt-tr-en"})
    assert not bk.OpusBackend(bk.ModelCache(budget_mb=100000)).supports("tr", "en")


def test_base_install_is_light():
    import re
    from pathlib import Path
    text = Path(__file__).resolve().parents[1].joinpath("pyproject.toml").read_text(encoding="utf-8")
    base = re.search(r"^dependencies = \[(.*?)\]", text, re.S | re.M).group(1)
    assert "torch" not in base and "transformers" not in base
    assert re.search(r'^transformers = \[.*"torch', text, re.M)
    assert re.search(r'^8gb = \[.*small', text, re.M)


def test_repo_exists_offline_hub_means_false(monkeypatch):
    from glyphbridge import backends as bk
    huggingface_hub = pytest.importorskip("huggingface_hub")
    monkeypatch.setattr(bk, "_REPO_EXISTS", {})

    def down(self, name):
        raise OSError("no network")
    monkeypatch.setattr(huggingface_hub.HfApi, "repo_exists", down)
    assert bk.repo_exists("Helsinki-NLP/opus-mt-tr-en") is False


def test_consistency_findings_from_gemma_golden_run():
    from glyphbridge.checker import consistency
    # 24-hour vs 12-hour clock is the same time.
    assert consistency("Toplantı saat 14:30'da başlayacak.", "The meeting will begin at 2:30 p.m.") == []
    assert consistency("Toplantı saat 14:30'da.", "The meeting is at 3:30 p.m.") != []
    # Month names are not names.
    assert consistency("Sözleşme 15 Mart 2025'te sona eriyor.", "The contract expires on 15 March 2025.") == []
    # A sentence written twice is caught.
    out = consistency("Sözleşme 15 Mart 2025'te sona eriyor.",
                      "The contract expires on 15 March 2025. The contract expires on 15 March 2025.")
    assert out and out[0].startswith("repeated text")


def test_gemma_routes_latin_by_default(monkeypatch):
    from glyphbridge.backends import GEMMA_DEFAULT_LANGS
    assert "la" in GEMMA_DEFAULT_LANGS


def test_translation_memory_wins_before_models(tmp_path):
    from glyphbridge.memory import Memory
    mem = tmp_path / "idioms.tsv"
    mem.write_text("# src\ttgt\tsource\ttranslation\n"
                   "tr\ten\tGözden ırak olan gönülden de ırak olur.\tOut of sight, out of mind.\n",
                   encoding="utf-8")
    e = Engine(backends=[OPUS], checker=FakeChecker(), memory=Memory([str(mem)]))
    r = e.translate_batch(["gözden ırak olan  gönülden de ırak olur", "Merhaba dünya"], target="en", source="tr")
    assert r[0].translation == "Out of sight, out of mind." and r[0].model == "memory" and not r[0].flagged
    assert r[1].translation == "Hello world" and r[1].model == "opus:tr-en"
    # Other direction is not matched.
    assert e.memory.get("Gözden ırak olan gönülden de ırak olur.", "tr", "de") is None


def test_translation_memory_rejects_bad_rows(tmp_path):
    from glyphbridge.memory import Memory
    bad = tmp_path / "bad.tsv"
    bad.write_text("tr\ten\tonly three columns\n", encoding="utf-8")
    with pytest.raises(ValueError, match="bad.tsv:1"):
        Memory([str(bad)])


def test_cli_memory_option_sets_env(tmp_path, monkeypatch):
    from glyphbridge import cli
    import os
    monkeypatch.setenv("GLYPHBRIDGE_MEMORY", "")   # so monkeypatch restores it after main() writes it
    monkeypatch.delenv("GLYPHBRIDGE_MEMORY")
    monkeypatch.setattr(cli, "cmd_translate", lambda args: 0, raising=False)
    parser = cli.build_parser()
    args = parser.parse_args(["translate", "x", "--to", "en", "--memory", "a.tsv", "--memory", "b.tsv"])
    assert args.memory == ["a.tsv", "b.tsv"]
    monkeypatch.setattr(cli, "build_parser", lambda: parser)
    args.func = lambda a: 0
    parser.parse_args = lambda argv=None: args
    assert cli.main([]) == 0
    assert os.environ["GLYPHBRIDGE_MEMORY"] == os.pathsep.join(["a.tsv", "b.tsv"])


def test_opus_group_model_serves_latin_to_english_only():
    from glyphbridge.backends import ModelCache, OpusBackend, OpusGroupBackend
    g = OpusGroupBackend(ModelCache(budget_mb=100000))
    assert g._names("la", "en") == ["Helsinki-NLP/opus-mt-itc-en"]
    assert g._names("la", "de") == [] and g._names("tr", "en") == []
    assert "Helsinki-NLP/opus-mt-itc-en" not in OpusBackend(ModelCache(budget_mb=1))._names("la", "en")


class FakeEmotion:
    """Tone from keywords: 'love/Hello' positive, 'hate/BAD' negative."""
    def __init__(self):
        from glyphbridge.emotion import Emotion
        self._real = Emotion()

    def enabled(self):
        return True

    def labels(self, texts):
        def one(t):
            low = t.lower()
            if "hate" in low or "nefret" in low or "bad" in low:
                return ("negative", 0.95)
            if "love" in low or "seviyorum" in low or "hello" in low or "merhaba" in low:
                return ("positive", 0.95)
            return ("neutral", 0.9)
        return [one(t) for t in texts]

    def flipped(self, a, b):
        return self._real.flipped(a, b)


def test_emotion_module_flags_tone_flip_and_tries_next_card():
    flipper = FakeBackend("flipper", {("tr", "en"): {"Seni seviyorum": "I hate you"}})
    good = FakeBackend("good", {("tr", "en"): {"Seni seviyorum": "I love you"}})
    e = Engine(backends=[flipper, good], checker=FakeChecker(), memory=None, emotion=FakeEmotion())
    r = e.translate("Seni seviyorum", target="en", source="tr")
    assert r.translation == "I love you" and r.model == "good:tr-en" and r.tone == "positive"
    assert r.attempts == ["flipper:tr-en", "good:tr-en"]


def test_emotion_flip_rules():
    from glyphbridge.emotion import Emotion
    em = Emotion()
    assert em.flipped(("positive", 0.9), ("negative", 0.8)) == "tone changed: positive -> negative"
    assert em.flipped(("positive", 0.9), ("neutral", 0.99)) is None      # softer is not a flip
    assert em.flipped(("positive", 0.55), ("negative", 0.9)) is None     # unsure source
    assert em.flipped(None, ("negative", 0.9)) is None


def test_emotion_module_is_off_without_card(monkeypatch):
    from glyphbridge import cards
    from glyphbridge.emotion import Emotion
    monkeypatch.delenv("GLYPHBRIDGE_EMOTION", raising=False)
    monkeypatch.setattr(cards, "is_installed", lambda repo, cached=None: False)
    assert Emotion().labels(["x", "y"]) == [None, None]
    monkeypatch.setenv("GLYPHBRIDGE_EMOTION", "0")
    monkeypatch.setattr(cards, "is_installed", lambda repo, cached=None: True)
    assert not Emotion().enabled()


def test_hymt2_card_is_pinned_and_off_by_default(monkeypatch):
    from glyphbridge import backends as bk
    from glyphbridge.cards import CARDS
    c = CARDS["hymt2-q4"]
    assert c.license == "Apache-2.0" and len(c.revision) == 40 and c.sha256
    monkeypatch.delenv("GLYPHBRIDGE_ENABLE_HYMT", raising=False)
    monkeypatch.setattr(bk, "is_installed", lambda repo, cached=None: False)
    b = bk.HyMT2Q4Backend(bk.ModelCache(budget_mb=100000))
    assert not b.supports("tr", "en")
    monkeypatch.setenv("GLYPHBRIDGE_ENABLE_HYMT", "1")
    assert b.supports("tr", "en") and not b.supports("la", "en")
    assert "into Turkish" in b.prompt("Hello", "tr")


def test_golden_sets_are_well_formed_and_v2_keeps_v1():
    # A released set must never change: golden-v2 starts with every golden-v1 row, unchanged.
    import pathlib
    root = pathlib.Path(__file__).parent / "golden"
    known = {"general", "questions", "names", "numbers", "dates", "negation", "idioms",
             "technical", "medical", "formal", "morphology", "long", "low-resource"}

    def rows(path):
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                parts = line.split("\t")
                assert len(parts) == 3, (path.name, line)
                assert parts[0] in known, (path.name, parts[0])
                assert parts[1].strip() and parts[2].strip(), (path.name, line)
                out.append(tuple(parts))
        return out

    for version in ("v1", "v2"):
        for path in sorted((root / version).glob("*.tsv")):
            r = rows(path)
            assert len({s for _, s, _ in r}) == len(r), f"duplicate source in {version}/{path.name}"
    for path in sorted((root / "v1").glob("*.tsv")):
        old, new = rows(path), rows(root / "v2" / path.name)
        assert new[:len(old)] == old, f"v2/{path.name} must start with the v1 rows"
    assert sum(len(rows(p)) for p in (root / "v2").glob("*.tsv")) >= 200
    for path in sorted((root / "v2").glob("*.tsv")):
        assert (root / "v3" / path.name).read_bytes() == path.read_bytes(), f"v3/{path.name} must equal v2"
    for version in ("v3",):
        for path in sorted((root / version).glob("*.tsv")):
            r = rows(path)
            assert len({s for _, s, _ in r}) == len(r), f"duplicate source in {version}/{path.name}"
    assert len(list((root / "v3").glob("*.tsv"))) >= 21


def test_german_capitalised_nouns_are_not_names():
    from glyphbridge.checker import consistency
    src = "Bitte starten Sie den Rechner neu, um die Installation abzuschließen."
    out = "Please restart the computer to complete the installation."
    assert consistency(src, out, "de") == []
    # Other languages keep the name check.
    assert consistency("Yesterday Maria was in Berlin.", "Dün Anna Berlin'deydi.", "en") == ["name Maria missing"]


def test_broken_opus_model_is_skipped():
    from glyphbridge.backends import OpusBackend
    names = OpusBackend()._names("ar", "en")
    assert "Helsinki-NLP/opus-mt-tc-big-ar-en" not in names
    assert "Helsinki-NLP/opus-mt-ar-en" in names
    assert OpusBackend()._names("tr", "en")[0] == "Helsinki-NLP/opus-mt-tc-big-tr-en"


def test_without_target_glyphbridge_asks_instead_of_answering(monkeypatch):
    import glyphbridge.engine as eng
    from fastapi.testclient import TestClient
    from glyphbridge.server import create_app
    monkeypatch.setattr(eng.lid, "detect", lambda text: "en")
    monkeypatch.delenv("GLYPHBRIDGE_API_KEY", raising=False)
    ask = eng.ask_target("How are you?")
    assert ask["needs_target"] and ask["question"] == eng.ASK_TARGET_EN
    assert eng.parse_language("Almanca") == "de" and eng.parse_language("German") == "de"
    assert eng.parse_language("hello there") is None

    class Fake:
        def translate(self, text, target, source="auto"):
            return eng.TranslationResult(f"[{target}] {text}", source, target, 0.9, "fake")

        def translate_batch(self, texts, target, source="auto"):
            return [self.translate(t, target, source) for t in texts]

    app = create_app(engine=Fake())
    c = TestClient(app)
    r = c.post("/v1/translate", json={"text": "How are you?"})
    assert r.status_code == 422 and r.json()["detail"]["needs_target"]
    r = c.post("/v1/chat/completions", json={"model": "glyphbridge",
                                             "messages": [{"role": "user", "content": "How are you?"}]})
    assert r.json()["choices"][0]["message"]["content"] == eng.ASK_TARGET_EN
    r = c.post("/v1/chat/completions", json={"model": "glyphbridge", "messages": [
        {"role": "user", "content": "How are you?"},
        {"role": "assistant", "content": eng.ASK_TARGET_EN},
        {"role": "user", "content": "Almanca"}]})
    assert r.json()["choices"][0]["message"]["content"] == "[de] How are you?"


def test_cli_without_target_asks_and_does_not_translate(monkeypatch, capsys):
    from glyphbridge import cli
    import glyphbridge.engine as eng
    monkeypatch.setattr(eng.lid, "detect", lambda text: "en")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False, raising=False)
    rc = cli.main(["translate", "How are you?", "--json"])
    assert rc == 3
    assert '"needs_target": true' in capsys.readouterr().out


def test_cache_survives_changing_free_ram(monkeypatch):
    # Free RAM changes between calls on a real PC; that alone must not empty the cache.
    from glyphbridge import cards
    calls = []

    class Counting(FakeBackend):
        def translate(self, texts, s, t):
            calls.append(self.name)
            return super().translate(texts, s, t)

    budgets = iter([5000, 5100, 4900, 5050])
    monkeypatch.setattr(cards, "ram_budget_mb", lambda: next(budgets, 5000))
    e = Engine(backends=[Counting("opus", OPUS.table)], checker=FakeChecker())
    e.translate("Merhaba dünya", "en", "tr")
    e.translate("Merhaba dünya", "en", "tr")
    assert calls == ["opus"]


def test_measured_route_table_puts_best_card_first(monkeypatch):
    from glyphbridge import routes
    a, b = FakeBackend("hymt2-q4", OPUS.table), FakeBackend("opus", OPUS.table)
    e = Engine(backends=[a, b], checker=FakeChecker())
    # tr-en: opus measured best although hymt2-q4 comes first in the default order.
    assert [r[0][0].name for r in e.candidates("tr", "en")][:2] == ["opus", "hymt2-q4"]
    monkeypatch.setenv("GLYPHBRIDGE_ROUTES", "0")
    assert [r[0][0].name for r in e.candidates("tr", "en")][:2] == ["hymt2-q4", "opus"]
    monkeypatch.delenv("GLYPHBRIDGE_ROUTES")
    # A pair without numbers keeps the default order.
    assert routes.rank(["hymt2-q4", "opus"], "xx", "yy") == [0, 1]
    for pair, (cards, why) in routes.ROUTES.items():
        assert cards and why and "-" in pair


def test_meaning_mode_adds_idiom_hint_only_when_on(monkeypatch):
    from glyphbridge import backends
    monkeypatch.delenv("GLYPHBRIDGE_MEANING", raising=False)
    assert backends.MEANING_HINT not in backends.gemma_prompt("Damlaya damlaya göl olur.", "tr", "en")
    assert backends.MEANING_HINT not in backends.HyMT2Q4Backend.prompt("x", "en")
    monkeypatch.setenv("GLYPHBRIDGE_MEANING", "1")
    assert backends.MEANING_HINT in backends.gemma_prompt("Damlaya damlaya göl olur.", "tr", "en")
    assert backends.MEANING_HINT in backends.HyMT2Q4Backend.prompt("x", "en")


def test_low_ram_settings(monkeypatch, tmp_path):
    from glyphbridge import backends
    monkeypatch.delenv("GLYPHBRIDGE_LOW_RAM", raising=False)
    assert not backends.low_ram()
    monkeypatch.setenv("GLYPHBRIDGE_LOW_RAM", "1")
    monkeypatch.setenv("GLYPHBRIDGE_LOW_RAM_MB", "2500")
    monkeypatch.setenv("GLYPHBRIDGE_OFFLOAD_DIR", str(tmp_path / "off"))
    assert backends.low_ram() and backends.low_ram_budget_mb() == 2500
    assert backends.offload_dir() == str(tmp_path / "off") and (tmp_path / "off").is_dir()


def test_language_coverage_from_installed_cards(monkeypatch):
    from glyphbridge import cards, coverage
    cached = {"Helsinki-NLP/opus-mt-tc-big-tr-en", "Helsinki-NLP/opus-mt-ar-en", cards.CARDS["hymt2-q4"].repo}
    monkeypatch.setattr(coverage, "_madlad_tags", lambda repo: {"yo", "ha", "tr"})
    by = coverage.by_card(cached)
    assert by["opus"] == {"tr", "en", "ar"} and "fa" in by["hymt2-q4"] and "madlad-int8" not in by
    by = coverage.by_card(cached | {cards.CARDS["madlad-int8"].repo})
    assert by["madlad-int8"] == {"yo", "ha", "tr"}
    rows = dict(coverage.table(cached | {cards.CARDS["madlad-int8"].repo}))
    assert rows["tr"] == ["hymt2-q4", "madlad-int8", "opus"] and rows["yo"] == ["madlad-int8"]


def test_punctuation_only_output_is_an_error():
    from glyphbridge.checker import consistency
    assert consistency("저는 매일 아침 커피를 마십니다.", ".") == ["empty translation"]
    assert consistency("Ok.", "Tamam.") == []


def test_builtin_idiom_memory_is_opt_in_and_overridable(monkeypatch, tmp_path):
    from glyphbridge.memory import BUILTIN_IDIOMS, Memory
    monkeypatch.delenv("GLYPHBRIDGE_MEMORY", raising=False)
    monkeypatch.delenv("GLYPHBRIDGE_IDIOMS", raising=False)
    assert len(Memory.from_env()) == 0
    monkeypatch.setenv("GLYPHBRIDGE_IDIOMS", "1")
    m = Memory.from_env()
    assert len(m) >= 80 and m.get("Damlaya damlaya göl olur.", "tr", "en") == "Every little helps."
    assert m.get("Every little helps", "en", "tr") == "Damlaya damlaya göl olur."
    own = tmp_path / "mine.tsv"
    own.write_text("tr\ten\tDamlaya damlaya göl olur.\tLittle drops make a lake.\n", encoding="utf-8")
    monkeypatch.setenv("GLYPHBRIDGE_MEMORY", str(own))
    assert Memory.from_env().get("damlaya damlaya göl olur", "tr", "en") == "Little drops make a lake."
    assert BUILTIN_IDIOMS.endswith("idioms.tsv")


def test_gguf_card_on_unsupported_cpu_is_skipped_not_fatal():
    from glyphbridge import backends

    def Crashing(**kw):
        raise OSError("[WinError -1073741795] Windows Error 0xc000001d")

    with pytest.raises(backends.BackendUnavailable):
        backends._llama(Crashing, "x.gguf")


def test_flores_reader_reads_aligned_lines_without_extracting(tmp_path):
    import importlib.util
    import io
    import tarfile
    spec = importlib.util.spec_from_file_location("flores", "scripts/flores.py")
    flores = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(flores)
    path = tmp_path / "f.tar.gz"
    with tarfile.open(path, "w:gz") as tar:
        for code, text in [("eng_Latn", "One.\nTwo.\nThree.\n"), ("tur_Latn", "Bir.\nİki.\nÜç.\n")]:
            data = text.encode("utf-8")
            info = tarfile.TarInfo(f"flores200_dataset/devtest/{code}.devtest")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    with tarfile.open(path, "r:gz") as tar:
        assert flores.read(tar, "tur_Latn", 2) == ["Bir.", "İki."]
        assert flores.read(tar, "eng_Latn", 2) == ["One.", "Two."]
    assert all(len(v) in (2, 3) for v in flores.LANGS.values()) and len(flores.LANGS) == 50


def test_target_language_answers_in_many_languages():
    from glyphbridge.engine import parse_language as p
    for answer, code in [("Almanca", "de"), ("Deutsch", "de"), ("Español", "es"), ("русский", "ru"),
                         ("العربية", "ar"), ("日本語", "ja"), ("Kiswahili", "sw"), ("Yorùbá", "yo"),
                         ("Süryanice", "syr"), ("fa", "fa"), ("sw", "sw"), (" Bahasa  Indonesia. ", "id")]:
        assert p(answer) == code, answer
    for not_a_language in ["hi", "no", "ok", "How are you?", "xyz", "Merhaba"]:
        assert p(not_a_language) is None, not_a_language


def test_loaded_cards_count_as_freeable_ram(monkeypatch):
    from glyphbridge import backends, cards, engine as eng
    monkeypatch.setenv("GLYPHBRIDGE_RAM_BUDGET_MB", "2000")
    monkeypatch.setattr(backends.CACHE, "_items", backends.CACHE._items.__class__({"x": (object(), 4000)}))
    assert eng.usable_ram_mb() == 6000
    small, big = FakeBackend("hymt2-q4", OPUS.table), FakeBackend("madlad-int8", OPUS.table)
    small.ram_mb, big.ram_mb = 2200, 5500
    e = Engine(backends=[small, big], checker=FakeChecker())
    monkeypatch.setitem(__import__("glyphbridge.routes", fromlist=["x"]).ROUTES, "tr-en",
                        (["madlad-int8", "hymt2-q4"], "test"))
    # 5500 MB fits once the 4000 MB already loaded can be unloaded: the measured-best card goes first.
    assert [r[0][0].name for r in e.candidates("tr", "en")][:2] == ["madlad-int8", "hymt2-q4"]


# --- Ottoman Turkish OCR pipeline (ota-ocr card faked) ---------------------------------
def _fake_page():
    from PIL import Image, ImageDraw
    img = Image.new("L", (400, 200), 255)
    d = ImageDraw.Draw(img)
    for top in (20, 80, 140):
        d.rectangle((60, top, 340, top + 20), fill=0)       # a line of "letters"
        d.rectangle((100, top - 5, 104, top - 3), fill=0)    # dots above, 2 blank rows away
    d.point((5, 190), fill=0)                                # a speck of noise
    return img


def test_segment_lines_finds_printed_lines():
    from glyphbridge import ottoman
    boxes = ottoman.segment_lines(_fake_page())
    assert len(boxes) == 3
    tops = [b[1] for b in boxes]
    assert tops == sorted(tops)
    for (left, top, right, bottom), line_top in zip(boxes, (20, 80, 140)):
        assert top <= line_top - 5 and bottom >= line_top + 20   # dots kept with their line
        assert 50 <= left <= 60 and 340 <= right <= 350


def test_read_page_marks_every_line_for_review(tmp_path):
    from glyphbridge import ottoman
    page = tmp_path / "page.png"
    _fake_page().save(page)
    texts = iter(["هلاک ایدر ازایسه", "", "Hello"])
    lines = ottoman.read_page(str(page), reader=lambda img: next(texts))
    assert [line.text for line in lines] == ["هلاک ایدر ازایسه", "", "Hello"]
    assert all(line.expert_review_required for line in lines)
    assert lines[0].detected_script == "Arab" and lines[0].notes == []
    assert lines[1].notes == ["empty OCR output"]
    assert "not in Arabic script" in lines[2].notes[0]


def test_azra_prepare_rounds_to_64():
    from PIL import Image
    from glyphbridge.ottoman import AzraOCR
    assert AzraOCR.prepare(Image.new("L", (130, 40))).size == (192, 64)
    assert AzraOCR.prepare(Image.new("RGB", (128, 64))).size == (128, 64)


def test_ota_ocr_card_is_pinned_apache_and_skips_samples():
    from glyphbridge.cards import ALLOW_PATTERNS, CARDS
    c = CARDS["ota-ocr"]
    assert c.license == "Apache-2.0" and len(c.revision) == 40
    assert dict(c.sha256)["model.safetensors"].startswith("dc497f9b")
    assert "model.safetensors" in ALLOW_PATTERNS["ota-ocr"] and not any("png" in p for p in ALLOW_PATTERNS["ota-ocr"])


def test_cli_ottoman(tmp_path, monkeypatch, capsys):
    from glyphbridge import ottoman
    page = tmp_path / "page.png"
    _fake_page().save(page)
    monkeypatch.setattr(ottoman.AzraOCR, "read_line", lambda self, img: "اغزی محکم باغلنوب")
    assert cli.main(["ottoman", str(page), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert len(data["lines"]) == 3 and data["output"].endswith("page.ota.txt")
    assert (tmp_path / "page.ota.txt").read_text(encoding="utf-8").count("\n") == 2


# --- Glossary: term consistency across a document -------------------------------------
def _glossary(tmp_path, rows):
    from glyphbridge.glossary import Glossary
    f = tmp_path / "glossary.tsv"
    f.write_text("# src\ttgt\tterm\ttranslation\n" + "".join("\t".join(r) + "\n" for r in rows), encoding="utf-8")
    return Glossary([str(f)])


def test_glossary_matches_suffixes_case_and_turkish_i(tmp_path):
    g = _glossary(tmp_path, [("tr", "en", "Belediye", "Municipality"), ("tr", "en", "İstanbul Boğazı", "Bosphorus")])
    assert g.check("Belediye'ye gittik.", "We went to the municipality.", "tr", "en") == []
    assert g.check("BELEDİYELER toplandı.", "The town halls met.", "tr", "en") == ["glossary: 'Belediye' should be 'Municipality'"]
    assert g.check("istanbul boğazında", "on the Bosphorus", "tr", "en") == []
    assert g.check("Hiçbir terim yok.", "No term.", "tr", "en") == []
    assert g.check("Belediye", "Parliament", "en", "tr") == []  # other direction: no entries


def test_glossary_sends_sentence_to_next_card_then_flags(tmp_path):
    g = _glossary(tmp_path, [("tr", "en", "Belediye", "Municipality")])
    first = FakeBackend("opus", {("tr", "en"): {"Belediye toplandı.": "The town hall met."}})
    second = FakeBackend("madlad", {("tr", "en"): {"Belediye toplandı.": "The Municipality met."}}, prob=0.8)
    r = Engine(backends=[first, second], checker=FakeChecker(), glossary=g).translate(
        "Belediye toplandı.", target="en", source="tr")
    assert r.translation == "The Municipality met." and not r.flagged
    only = Engine(backends=[first], checker=FakeChecker(), glossary=g).translate("Belediye toplandı.", target="en", source="tr")
    assert only.flagged and only.expert_review_required
    assert only.consistency_issues == ["glossary: 'Belediye' should be 'Municipality'"]


def test_glossary_bad_file(tmp_path):
    from glyphbridge.glossary import Glossary
    f = tmp_path / "g.tsv"
    f.write_text("tr\ten\tonly three\n", encoding="utf-8")
    with pytest.raises(ValueError):
        Glossary([str(f)])


def test_cli_glossary_flag_sets_env(monkeypatch, tmp_path):
    import os
    monkeypatch.delenv("GLYPHBRIDGE_GLOSSARY", raising=False)
    g = tmp_path / "g.tsv"
    g.write_text("", encoding="utf-8")
    monkeypatch.setattr(cli, "_cmd_translate", lambda args: 0)
    assert cli.main(["translate", "x", "--to", "en", "--glossary", str(g)]) == 0
    assert os.environ["GLYPHBRIDGE_GLOSSARY"] == str(g)
    monkeypatch.delenv("GLYPHBRIDGE_GLOSSARY")


# --- FLORES script: both directions (no download: reader and scorer faked) ------------
def _flores():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "scripts" / "flores.py"
    spec = importlib.util.spec_from_file_location("flores_script", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _EchoEngine:
    def __init__(self):
        self.calls = []

    def translate_batch(self, texts, target, source):
        self.calls.append((source, target, list(texts)))
        if source == "wo" or target == "wo":
            raise TranslationError("no card")
        return [engine_mod.TranslationResult(t, source, target, 0.9, "fake:x") for t in texts]


def test_flores_both_directions():
    fl = _flores()
    data = {"eng_Latn": ["Hello", "World"], "tur_Latn": ["Merhaba", "Dünya"], "wol_Latn": ["Salaam", "Adduna"]}
    read = lambda code, n: data[code][:n]
    eng = _EchoEngine()
    rows, rep = fl.evaluate(eng, ["tur_Latn", "wol_Latn"], 2, "en-x", read,
                            chrf_fn=lambda hyp, ref: 100.0 if hyp == ref else 0.0, log=lambda *_: None)
    assert eng.calls[0] == ("en", "tr", ["Hello", "World"])
    assert rep["tur_Latn"]["chrf"] == 0.0           # echo of English scored against Turkish
    assert "error" in rep["wol_Latn"] and rows[1].count("|") == rows[0].count("|")
    eng = _EchoEngine()
    rows, rep = fl.evaluate(eng, ["tur_Latn"], 2, "x-en", read,
                            chrf_fn=lambda hyp, ref: 100.0 if hyp == ["Merhaba", "Dünya"] and ref == ["Hello", "World"] else 0.0,
                            log=lambda *_: None)
    assert eng.calls[0] == ("tr", "en", ["Merhaba", "Dünya"]) and rep["tur_Latn"]["chrf"] == 100.0


# --- Speed profiles -------------------------------------------------------------------
def test_profile_fills_only_unset_settings():
    from glyphbridge import profiles
    env = {"GLYPHBRIDGE_BACKENDS": "hymt2-q4"}
    applied = profiles.apply("fast", env)
    assert env["GLYPHBRIDGE_BACKENDS"] == "hymt2-q4"          # the user's own choice wins
    assert env["GLYPHBRIDGE_DISABLE_CHECKER"] == "1" and "GLYPHBRIDGE_BACKENDS" not in applied
    assert profiles.apply("balanced", {}) == {}
    assert profiles.apply("low-ram", {})["GLYPHBRIDGE_MAX_MODELS"] == "1"
    with pytest.raises(ValueError):
        profiles.apply("turbo", {})


def test_cli_profile_flag(monkeypatch):
    import os
    for k in ("GLYPHBRIDGE_PROFILE", "GLYPHBRIDGE_PREFER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(cli, "_cmd_translate", lambda args: 0)
    assert cli.main(["--profile", "quality", "translate", "x", "--to", "en"]) == 0
    assert os.environ["GLYPHBRIDGE_PREFER"] == "quality"
    monkeypatch.delenv("GLYPHBRIDGE_PREFER")
    monkeypatch.delenv("GLYPHBRIDGE_PROFILE")


def test_card_install_skips_unused_weight_formats():
    pytest.importorskip("huggingface_hub")
    from huggingface_hub.utils import filter_repo_objects
    from glyphbridge.cards import IGNORE_PATTERNS
    labse = ["model.safetensors", "pytorch_model.bin", "tf_model.h5", "flax_model.msgpack", "onnx/model.onnx",
             "2_Dense/pytorch_model.bin", "2_Dense/model.safetensors", "modules.json", "1_Pooling/config.json"]
    kept = set(filter_repo_objects(labse, ignore_patterns=IGNORE_PATTERNS["checker"]))
    assert kept == {"model.safetensors", "2_Dense/pytorch_model.bin", "2_Dense/model.safetensors",
                    "modules.json", "1_Pooling/config.json"}
    glot = ["model.bin", "model_v1.bin", "model_v4.bin", "model_v4_small.ftz", "config.json"]
    assert set(filter_repo_objects(glot, ignore_patterns=IGNORE_PATTERNS["lid"])) == {"model.bin", "config.json"}


def test_card_install_passes_patterns(monkeypatch):
    import sys
    import types
    from glyphbridge import cards
    seen = {}
    hub = types.SimpleNamespace(snapshot_download=lambda repo, **kw: seen.update(kw) or "/p",
                                hf_hub_download=None, scan_cache_dir=None)
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    monkeypatch.setattr(cards, "verify", lambda cid: [])
    cards.install("whisper")
    assert "pytorch_model.bin" in seen["ignore_patterns"] and seen["allow_patterns"] is None


def test_cli_ocr_only_writes_editable_text(tmp_path, monkeypatch, capsys):
    from glyphbridge import documents
    monkeypatch.setattr(documents, "ocr_regions", lambda path, source="auto": [
        {"text": "Merhaba dünya", "box": (0, 0, 9, 9), "ocr_confidence": 0.9}])
    img = tmp_path / "photo.png"
    img.write_bytes(b"")
    assert cli.main(["translate", "--file", str(img), "--ocr-only"]) == 0
    assert (tmp_path / "photo.ocr.txt").read_text(encoding="utf-8") == "Merhaba dünya"
    assert "Correct the text" in capsys.readouterr().err


# --- Live camera: /v1/photo and /camera ----------------------------------------------
def _png_b64():
    import base64
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 20), "white").save(buf, "PNG")
    return base64.b64encode(buf.getvalue()).decode()


def test_photo_endpoint_returns_boxes(eng, monkeypatch):
    from glyphbridge import documents
    monkeypatch.setattr(documents, "ocr_regions", lambda path, source="auto": [
        {"text": "Merhaba dünya", "box": (1, 2, 30, 12), "ocr_confidence": 0.9}])
    client = TestClient(create_app(engine=eng, api_key="k"))
    body = {"image": "data:image/png;base64," + _png_b64(), "source": "tr", "target": "en"}
    assert client.post("/v1/photo", json=body).status_code == 401
    r = client.post("/v1/photo", json=body, headers={"Authorization": "Bearer k"})
    assert r.status_code == 200
    line = r.json()["lines"][0]
    assert line["translation"] == "Hello world" and line["box"] == [1, 2, 30, 12]


def test_photo_endpoint_rejects_bad_input(eng):
    from glyphbridge import server
    client = TestClient(create_app(engine=eng))
    assert client.post("/v1/photo", json={"image": "not base64!!", "target": "en"}).status_code == 422
    big = "A" * (server.MAX_PHOTO_BYTES * 4 // 3 + 100)
    assert client.post("/v1/photo", json={"image": big, "target": "en"}).status_code == 413


def test_camera_page_draws_on_canvas_only(eng):
    client = TestClient(create_app(engine=eng))
    r = client.get("/camera")
    assert r.status_code == 200 and "getUserMedia" in r.text and "/v1/photo" in r.text
    assert "innerHTML" not in r.text  # OCR/translation text is never inserted as HTML


def test_profiles_bench_table_and_child(monkeypatch, tmp_path):
    pytest.importorskip("psutil")
    import importlib.util
    import sys
    import types
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location("profiles_bench", root / "scripts" / "profiles_bench.py")
    pb = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pb)
    rows = [{"profile": "fast", "sentences": 2, "first_s": 1.0, "per_sentence_s": 0.2, "peak_ram_mb": 900,
             "chrf": 70.1, "flagged": 0}, {"profile": "quality", "error": "No backend could translate"}]
    t = pb.table(rows)
    assert "| fast | 2 | 1.0 | 0.2 | 900 | **70.1** | 0 |" in t and "error: No backend" in t
    golden = tmp_path / "tr-en.tsv"
    golden.write_text("general\tMerhaba dünya\tHello world\ngeneral\tNasılsın?\tHow are you?\n", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "sacrebleu", types.SimpleNamespace(
        corpus_chrf=lambda h, r: types.SimpleNamespace(score=100.0 if h == r[0] else 0.0)))
    monkeypatch.setattr(engine_mod, "Engine", lambda: Engine(backends=[OPUS], checker=FakeChecker()))
    monkeypatch.delenv("GLYPHBRIDGE_BACKENDS", raising=False)
    res = pb.child("balanced", [str(golden)])
    assert res["sentences"] == 2 and res["chrf"] == 100.0 and res["peak_ram_mb"] > 0
    monkeypatch.delenv("GLYPHBRIDGE_PROFILE", raising=False)


# --- Context window (opt-in) ------------------------------------------------------------
def test_context_off_keeps_measured_prompts(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.delenv("GLYPHBRIDGE_CONTEXT", raising=False)
    bk.set_context({"B": "A"})
    try:
        assert bk.CONTEXT_HINT not in bk.gemma_prompt("B", "tr", "en")
        assert bk.CONTEXT_HINT not in bk.HyMT2Q4Backend.prompt("B", "en")
    finally:
        bk.set_context({})


def test_context_on_adds_preceding_paragraph(monkeypatch):
    from glyphbridge import backends as bk
    monkeypatch.setenv("GLYPHBRIDGE_CONTEXT", "1")
    bk.set_context({"O geldi.": "Ayşe kapıyı açtı."})
    try:
        p = bk.gemma_prompt("O geldi.", "tr", "en")
        assert bk.CONTEXT_HINT in p and "Ayşe kapıyı açtı." in p
        assert p.index("Ayşe kapıyı açtı.") < p.rindex("O geldi.")  # context first, then the text
        assert "Ayşe kapıyı açtı." in bk.HyMT2Q4Backend.prompt("O geldi.", "en")
    finally:
        bk.set_context({})


class _ContextSpy(Backend):
    name = "spy"

    def __init__(self):
        self.seen = []

    def supports(self, s, t):
        return True

    def translate(self, texts, s, t):
        from glyphbridge import backends as bk
        self.seen += [(x, bk.context_for(x)) for x in texts]
        return [(x.upper(), 0.9) for x in texts]


def test_engine_passes_context_and_keys_cache_by_it(monkeypatch):
    monkeypatch.setenv("GLYPHBRIDGE_CONTEXT", "1")
    spy = _ContextSpy()
    e = Engine(backends=[spy], checker=FakeChecker())
    e.translate_batch(["Ayşe kapıyı açtı.", "O geldi."], target="en", source="tr")
    assert ("O geldi.", "Ayşe kapıyı açtı.") in spy.seen and ("Ayşe kapıyı açtı.", "") in spy.seen
    e.translate_batch(["Ali pencereyi kapadı.", "O geldi."], target="en", source="tr")
    assert ("O geldi.", "Ali pencereyi kapadı.") in spy.seen  # new context -> not a cache hit
    from glyphbridge import backends as bk
    assert bk.context_for("O geldi.") == ""  # cleared after the batch


def test_opus_install_skips_tensorflow_copy(monkeypatch):
    import sys
    import types
    from glyphbridge import cards
    seen = {}
    hub = types.SimpleNamespace(snapshot_download=lambda repo, **kw: seen.update(repo=repo, **kw) or "/p")
    monkeypatch.setitem(sys.modules, "huggingface_hub", hub)
    cards.install("opus:yo-en")
    assert "tf_model.h5" in seen["ignore_patterns"]


def test_ottoman_letters_normalized_to_persian_forms():
    from glyphbridge.ottoman import normalize_ottoman
    assert normalize_ottoman("هلاك ايدر") == "هلاک ایدر"
    assert normalize_ottoman("غرسى") == "غرسی"
    assert normalize_ottoman("ونازک") == "ونازک"  # already Ottoman: unchanged


# -- free-memory card choice (ditto-code idea, 27.11.2026) -------------------------
def _free_cache(monkeypatch, tmp_path, free):
    import glyphbridge.backends as bk
    monkeypatch.delenv("GLYPHBRIDGE_RAM_BUDGET_MB", raising=False)
    monkeypatch.setenv("GLYPHBRIDGE_MEASURED_RAM", str(tmp_path / "measured.json"))
    monkeypatch.setenv("GLYPHBRIDGE_RAM_MARGIN_MB", "1000")
    state = {"free": free}
    monkeypatch.setattr(bk, "free_ram_mb", lambda: state["free"])
    monkeypatch.setattr(bk, "_process_rss_mb", lambda: None)
    return bk.ModelCache(max_models=5), state


def test_free_memory_mode_skips_card_that_does_not_fit(monkeypatch, tmp_path):
    cache, _ = _free_cache(monkeypatch, tmp_path, free=4000)       # 3000 MB usable
    assert cache.get("small", lambda: "S", 2000) == "S"
    assert cache.get("huge", lambda: "H", 5000) is None             # too big now
    assert not cache.failed("huge")                                 # not marked broken
    assert "huge" in cache.last_refusal and "5000" in cache.last_refusal


def test_free_memory_mode_keeps_loaded_card_when_unloading_cannot_help(monkeypatch, tmp_path):
    # Seen on an 8 GB laptop: a 5.5 GB card that could never fit unloaded the 2.2 GB card in
    # use, was refused anyway, and the next sentence had to load the small card again.
    cache, state = _free_cache(monkeypatch, tmp_path, free=3000)    # 2000 usable
    cache.get("small", lambda: "S", 1500)
    state["free"] = 1500                                            # the card now uses RAM
    assert cache.get("huge", lambda: "H", 5500) is None             # 500 usable + 1500 loaded < 5500
    assert list(cache._items) == ["small"]                          # still loaded
    assert "only 2000 MB" in cache.last_refusal                     # 1500 - 1000 spare + 1500 loaded


def test_free_memory_mode_unloads_old_cards_first(monkeypatch, tmp_path):
    cache, state = _free_cache(monkeypatch, tmp_path, free=2500)    # 1500 usable
    cache.get("a", lambda: "A", 1000)
    import glyphbridge.backends as bk
    real_unload = cache._unload_oldest
    def unload():
        real_unload()
        state["free"] += 1000                                       # unloading frees RAM
    monkeypatch.setattr(cache, "_unload_oldest", unload)
    assert cache.get("b", lambda: "B", 2000) == "B"
    assert list(cache._items) == ["b"]


def test_oversize_override(monkeypatch, tmp_path):
    cache, _ = _free_cache(monkeypatch, tmp_path, free=2000)
    monkeypatch.setenv("GLYPHBRIDGE_ALLOW_OVERSIZE", "1")
    assert cache.get("huge", lambda: "H", 9000) == "H"


def test_measured_ram_only_raises_the_estimate(monkeypatch, tmp_path):
    import glyphbridge.backends as bk
    cache, _ = _free_cache(monkeypatch, tmp_path, free=100000)
    rss = iter([1000, 4500])                                        # load grew the process 3500 MB
    monkeypatch.setattr(bk, "_process_rss_mb", lambda: next(rss))
    cache.get("card", lambda: "C", 2000)
    again = bk.ModelCache()
    assert again.need_mb("card", 2000) == 3500                      # remembered across processes
    assert again.need_mb("card", 6000) == 6000                      # never lowers an estimate


def test_room_counts_loaded_cards(monkeypatch, tmp_path):
    cache, _ = _free_cache(monkeypatch, tmp_path, free=3000)
    cache.get("a", lambda: "A", 1500)
    assert cache.room_mb() == 3000 - 1000 + 1500
    monkeypatch.setenv("GLYPHBRIDGE_RAM_BUDGET_MB", "4000")
    assert cache.budget_mb == 4000 and cache.room_mb() == 5500


def test_engine_last_resort_when_no_card_fits(monkeypatch, tmp_path):
    """On a full machine a translation must still come out: the smallest card is loaded anyway."""
    import glyphbridge.engine as eng
    cache, _ = _free_cache(monkeypatch, tmp_path, free=1200)       # only 200 MB usable
    monkeypatch.setattr(eng, "CACHE", cache)

    class CachedFake(FakeBackend):
        def translate(self, texts, s, t):
            if cache.get(self.name, lambda: self, self.ram_mb) is None:
                raise BackendUnavailable("too big right now")
            return super().translate(texts, s, t)

    big, small = CachedFake("big", OPUS.table), CachedFake("small", OPUS.table)
    big.ram_mb, small.ram_mb = 5000, 300
    e = Engine(backends=[big, small], checker=FakeChecker())
    r = e.translate("merhaba", "en", source="tr")
    assert "small" in r.model and cache.refusals >= 2
    assert not cache._force                                         # override switched off again


def test_missing_card_hint_names_card_size_and_ram():
    from glyphbridge.engine import missing_card_hint
    hint = missing_card_hint("tr", "en")
    assert "cards install hymt2-q4" in hint and "1.13 GB" in hint and "GB RAM" in hint
    assert "madlad-int8" in hint                                   # 400+ languages offered too
    rare = missing_card_hint("sw", "yo")                            # outside Hy-MT2's 36 languages
    assert "cards install madlad-int8" in rare and "hymt2-q4" not in rare


def test_hardware_settings_device_threads_gpu_layers(monkeypatch):
    from glyphbridge import backends
    for k in ("GLYPHBRIDGE_DEVICE", "GLYPHBRIDGE_THREADS", "GLYPHBRIDGE_GPU_LAYERS"):
        monkeypatch.delenv(k, raising=False)
    assert backends.device() == "cpu"
    assert backends.gpu_layers("cpu") == 0 and backends.gpu_layers("cuda") == -1
    assert backends.cpu_threads(3) == 3
    monkeypatch.setenv("GLYPHBRIDGE_DEVICE", "cuda")
    monkeypatch.setenv("GLYPHBRIDGE_THREADS", "2")
    monkeypatch.setenv("GLYPHBRIDGE_GPU_LAYERS", "16")
    assert backends.device() == "cuda" and backends.cpu_threads(3) == 2 and backends.gpu_layers("cuda") == 16
    monkeypatch.delenv("GLYPHBRIDGE_CT2_DEVICE", raising=False)
    monkeypatch.setattr(backends, "_gpu_compute_major", lambda: 8)  # not an RTX 50 (see ct2_device)
    assert all(b.device == "cuda" for b in backends.default_backends())


def test_hardware_sweep_plan_has_no_personal_fields():
    import os
    import pytest
    pytest.importorskip("psutil")
    import importlib.util
    spec = importlib.util.spec_from_file_location("hardware_sweep", os.path.join(
        os.path.dirname(__file__), "..", "scripts", "hardware_sweep.py"))
    hs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hs)
    info = hs.machine()
    assert set(info) == {"cpu", "cores_physical", "cores_logical", "ram_gb", "gpus", "os", "python", "id"}
    plan = hs.settings({**info, "gpus": [{"name": "x", "vram_mb": 12288}]}, hs.PHASES, [4, 8], [1, 4], 2.0)
    assert [c["phase"] for c in plan] == (["ram"] * 2 + ["threads"] * 2 + ["ram-gpu"] * 2
                                          + ["gpu"] * len(hs.GPU_LAYERS))
    assert len({hs.key(c) for c in plan}) == len(plan)
    assert hs.settings({**info, "gpus": []}, hs.PHASES, [4], [1], 2.0) == [
        c for c in hs.settings({**info, "gpus": []}, ["ram", "threads"], [4], [1], 2.0)]
    assert plan[0]["budget_mb"] == 2048 and plan[1]["budget_mb"] == 6144


def test_uzbek_cyrillic_output_is_written_in_latin():
    from glyphbridge.orthography import to_usual_script, uzbek_cyrillic_to_latin
    assert uzbek_cyrillic_to_latin("Бугун об-ҳаво яхши.") == "Bugun ob-havo yaxshi."
    assert uzbek_cyrillic_to_latin("Болалар паркда ўйнашмоқда.") == "Bolalar parkda o'ynashmoqda."
    assert uzbek_cyrillic_to_latin("Ер ва Ғарб, ШАҲАР, Шаҳар") == "Yer va G'arb, SHAHAR, Shahar"
    assert to_usual_script("Bugun ob-havo yaxshi.", "uz") == "Bugun ob-havo yaxshi."  # already Latin
    assert to_usual_script("Бугун", "uz-Cyrl") == "Бугун"  # Cyrillic asked for on purpose
    assert to_usual_script("Сегодня хорошо", "ru") == "Сегодня хорошо"  # other languages untouched


def test_engine_writes_uzbek_in_latin():
    fake = FakeBackend("cyr", {("en", "uz"): {"The weather is nice today.": "Бугун об-ҳаво яхши."}})
    from glyphbridge.memory import Memory
    e = Engine(backends=[fake], checker=FakeChecker(), memory=Memory(None))
    r = e.translate("The weather is nice today.", target="uz", source="en")
    assert r.translation == "Bugun ob-havo yaxshi."


def test_llama_cpu_autofix_downloads_only_dlls_and_retries(monkeypatch, tmp_path):
    import io
    import os
    import zipfile
    from glyphbridge import llama_cpu as L
    monkeypatch.setattr(L.sys, "platform", "win32")
    monkeypatch.setattr(L, "build", lambda: "b1")
    monkeypatch.setattr(L.os.path, "expanduser", lambda p: str(tmp_path))
    monkeypatch.delenv("GLYPHBRIDGE_LLAMA_LIB", raising=False)
    monkeypatch.delenv("GLYPHBRIDGE_LLAMA_AUTOFIX", raising=False)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ggml.dll", b"x")
        zf.writestr("ggml-cpu-haswell.dll", b"x")
        zf.writestr("llama-cli.exe", b"x")       # not kept
        zf.writestr("../evil.dll", b"x")         # no path escapes
    def fake_get(url, dest):
        assert url.startswith("https://github.com/ggml-org/llama.cpp/releases/download/b1/")
        open(dest, "wb").write(buf.getvalue())
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlretrieve", fake_get)
    calls = []
    def fake_probe(path, lib=None, timeout=300):
        calls.append(lib)
        L.last_error[:] = ["OSError: [WinError -1073741795] Windows Error 0xc000001d"]
        return 0 if lib else 1
    monkeypatch.setattr(L, "probe", fake_probe)
    assert L.fix("card.gguf", say=lambda *_: None) is True
    lib = L.folder("b1")
    assert sorted(os.listdir(lib)) == ["ggml-cpu-haswell.dll", "ggml.dll"]
    assert not (tmp_path / ".cache" / "glyphbridge" / "llama-cpu" / "evil.dll").exists()
    assert calls == [None, lib] and L.cached_lib() == lib


def test_llama_cpu_autofix_leaves_other_errors_alone(monkeypatch):
    from glyphbridge import llama_cpu as L
    monkeypatch.setattr(L.sys, "platform", "win32")
    monkeypatch.setattr(L, "cached_lib", lambda: None)
    monkeypatch.delenv("GLYPHBRIDGE_LLAMA_LIB", raising=False)
    def fake_probe(path, lib=None, timeout=300):
        L.last_error[:] = ["MemoryError"]
        return 1
    monkeypatch.setattr(L, "probe", fake_probe)
    monkeypatch.setattr(L, "download", lambda b: (_ for _ in ()).throw(AssertionError("no download")))
    assert L.fix("card.gguf", say=lambda *_: None) is False


def test_talk_translates_each_turn_into_the_other_language(monkeypatch):
    from glyphbridge import speech, lid
    said = {"t1.wav": "Merhaba, nasılsınız?", "t2.wav": "مرحبا، أنا بخير", "t3.wav": "Teşekkürler."}
    langs = {"Merhaba, nasılsınız?": "tr", "مرحبا، أنا بخير": "ar", "Teşekkürler.": None}
    monkeypatch.setattr(speech, "transcribe", lambda path, source="auto": said[path])
    monkeypatch.setattr(lid, "detect", lambda text: langs[text])
    asked = []

    class E:
        def translate_batch(self, texts, target, source):
            asked.append((source, target))
            return [engine_mod.TranslationResult(f"<{target}>{texts[0]}", source, target, 0.9, "fake")]
    monkeypatch.setattr(speech, "get_engine", lambda: E())
    spoken = []
    monkeypatch.setattr(speech, "speak", lambda text, lang, out: spoken.append(lang) or out)
    monkeypatch.setattr(speech, "play", lambda wav: None)
    lines = []
    n = speech.converse("tr", "ar", turns=iter(["t1.wav", None, "t2.wav", "t3.wav"]), emit=lines.append)
    # undetected third turn: the other person than last time (ar spoke last -> tr)
    assert n == 3 and asked == [("tr", "ar"), ("ar", "tr"), ("tr", "ar")]
    assert spoken == ["ar", "tr", "ar"]
    assert lines[0] == "[tr] Merhaba, nasılsınız?\n[ar] <ar>Merhaba, nasılsınız?"


def test_talk_without_a_voice_falls_back_to_text(monkeypatch):
    from glyphbridge import speech, lid
    monkeypatch.setattr(speech, "transcribe", lambda path, source="auto": "Hello there, how are you today?")
    monkeypatch.setattr(lid, "detect", lambda text: "en")

    class E:
        def translate_batch(self, texts, target, source):
            return [engine_mod.TranslationResult("Merhaba", source, target, 0.9, "fake")]
    monkeypatch.setattr(speech, "get_engine", lambda: E())
    def no_voice(text, lang, out):
        raise RuntimeError("no voice for 'tr'")
    monkeypatch.setattr(speech, "speak", no_voice)
    lines = []
    assert speech.converse("en", "tr", turns=iter(["a.wav", "b.wav"]), emit=lines.append) == 2
    assert sum("no speech for tr" in x for x in lines) == 1  # said once, then text only


def test_voice_choice_prefers_piper_then_mms(monkeypatch, tmp_path):
    from glyphbridge import speech
    for n in ("tr_TR-dfki-medium.onnx", "tr_TR-x-low.onnx", "en_US-a-high.onnx"):
        (tmp_path / n).write_bytes(b"x")
        (tmp_path / (n + ".json")).write_text("{}")
    monkeypatch.setattr(speech, "VOICES_DIR", str(tmp_path))
    assert speech.piper_voice("tr").endswith("tr_TR-dfki-medium.onnx")
    assert speech.piper_voice("ar") is None
    assert speech.iso3_codes("ar") == ["arb", "ara"] and speech.iso3_codes("quz") == ["quz"]
    tried = []
    monkeypatch.setattr(speech, "install_mms_voice", lambda lang: tried.append(lang) or "facebook/mms-tts-yor")
    catalog = {"tr_TR-dfki-medium": {"language": {"family": "tr"}, "quality": "medium", "files": {}}}
    assert speech.install_voice("tr", catalog=catalog) == "tr_TR-dfki-medium"
    assert speech.install_voice("yo", catalog=catalog) == "facebook/mms-tts-yor" and tried == ["yo"]


def test_decoding_loops_are_undone_but_real_repeats_kept():
    from glyphbridge.checker import drop_repeats as d
    assert d("Hello, and welcome.", "Saludos, y bienvenidos. Saludos y bienvenidos. Saludos y bienvenidos.") \
        == "Saludos, y bienvenidos."
    assert d("Hello, and welcome.", "سڵاو، سڵاو، سڵاو، سڵاو") == "سڵاو"
    assert d("Hello.", "你好。你好。欢迎。") == "你好。欢迎。"
    assert d("The breeze is nice.", "ፀሐይ ትበራለች እናም ጥሩ ነፋስ አለ። ጥሩ ነፋስ አለ።") == "ፀሐይ ትበራለች እናም ጥሩ ነፋስ አለ።"
    assert d("I said: go home. Go home.", "Dedim ki: eve git. Eve git.") == "Dedim ki: eve git. Eve git."
    assert d("Very, very, very good.", "Çok, çok, çok iyi.") == "Çok, çok, çok iyi."


def test_wrong_output_language_is_flagged(monkeypatch):
    from glyphbridge import lid
    monkeypatch.setattr(lid, "detect_strict", lambda text: "ckb")
    assert engine_mod.wrong_language("ئەمشەو نانی ئێوارە لەگەڵ خێزانەکەماندا دەخۆین", "ku") == \
        "wrong language: ckb instead of ku"
    monkeypatch.setattr(lid, "detect_strict", lambda text: "qu")
    assert engine_mod.wrong_language("Hoyqa allin tiempo kachkan kunan punchaw", "qu") == ""
    assert engine_mod.wrong_language("short", "ku") == ""


def test_long_batch_reaches_model_in_small_groups():
    """A 100-sentence document must not reach a beam-search model in one call (exit 137 on 16 GB)."""
    seen = []

    class Counting(FakeBackend):
        def translate(self, texts, s, t):
            seen.append(len(texts))
            return [(f"T{x}", self.prob) for x in texts]

    texts = [f"cümle {i}" for i in range(20)]
    rs = Engine(backends=[Counting("opus", {("tr", "en"): {}})], checker=FakeChecker()).translate_batch(
        texts, target="en", source="tr")
    assert max(seen) <= engine_mod.BATCH and sum(seen) == 20
    assert [r.translation for r in rs] == [f"T{x}" for x in texts]
