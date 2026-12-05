from scholia import anonymise as A

TEXT = ("Interviewer: Hi Sarah.\nSarah Jones: I work at Acme Ltd in Leeds. Dr Okafor said Sarah's team, Leedsy folks, "
        "email sarah@acme.com or +44 7700 900123. Then Mark came.")
FOUND = [{"text": "Sarah Jones", "type": "PERSON"}, {"text": "Sarah", "type": "PERSON"}, {"text": "Acme Ltd", "type": "ORG"},
         {"text": "Leeds", "type": "PLACE"}, {"text": "Okafor", "type": "PERSON"}]


def test_variants_share_a_label_and_text_is_otherwise_untouched():
    ents = A.build_entities([TEXT], FOUND, [])
    by = {e["text"]: e for e in ents}
    assert by["Sarah"]["label"] == by["Sarah Jones"]["label"] != by["Okafor"]["label"]
    out = A.apply(TEXT, ents)["plain"]
    assert "Sarah" not in out and "Acme" not in out and "sarah@acme.com" not in out and "7700" not in out
    assert "Leedsy folks" in out                          # whole words only: Leedsy is not Leeds
    assert out.startswith("Interviewer: Hi [Person A].") and "[Person A]'s team" in out
    assert "Mark came." in out                            # nothing else is changed


def test_labels_are_not_rematched_and_longest_wins():
    ents = [{"text": "Sarah", "type": "PERSON", "label": "[Person A]"}, {"text": "Sarah Jones", "type": "PERSON", "label": "[Person B]"},
            {"text": "Person", "type": "OTHER", "label": "[Person A]"}]
    r = A.apply("Sarah Jones met Sarah. Person X.", ents)
    assert r["plain"] == "[Person B] met [Person A]. [Person A] X."


def test_toggle_case_and_markers():
    ents = [{"text": "Will", "type": "PERSON", "label": "[Person A]", "match_case": True},
            {"text": "Leeds", "type": "PLACE", "label": "[Place A]", "include": False}]
    r = A.apply("Will said he will go to Leeds.", ents)
    assert r["plain"] == "[Person A] said he will go to Leeds."          # case-matched; unticked entity untouched
    assert "\u0001[Person A]\u0002" in r["marked"] and "\u0001Will\u0002" in r["original_marked"]
    assert A.apply("will WILL", [{"text": "will", "type": "PERSON", "label": "[X]"}])["plain"] == "[X] [X]"


def test_model_finds_are_validated():
    window = "Sarah lives in Leeds. The interviewer asked about it."
    raw = [{"text": "Sarah", "type": "PERSON"}, {"text": "Zanzibar", "type": "PLACE"}, {"text": "Interviewer", "type": "PERSON"},
           {"text": "[Person A]", "type": "PERSON"}, {"text": "42", "type": "OTHER"}, {"text": "leeds", "type": "bogus"}, "junk", {"text": 5}]
    got = {(e["text"], e["type"]) for e in A.clean_model_entities(raw, window)}
    assert got == {("Sarah", "PERSON"), ("leeds", "OTHER")}


def test_possible_misses_and_windows_and_terms():
    out = "We met Priya at the clinic. The Clinic opened early. Then Priya left. [Person A] stayed."
    assert [m["text"] for m in A.possible_misses(out)] == ["Priya"]        # 'Clinic' also appears lower-case, so it is a normal word
    big = "\n".join(f"line {i} " + "x" * 80 for i in range(400))
    ws = A.windows(big, 2000)
    assert all(len(w) <= 2000 for w in ws) and "".join(ws) == big
    assert A.parse_terms("Ana Ruiz\n;Zed\nq") == ["Ana Ruiz", "Zed"]


def test_mapping_csv_neutralises_formulas():
    csv_text = A.mapping_csv([{"label": "[Hidden 1]", "text": "=cmd()", "type": "TERM", "count": 2}])
    assert "'=cmd()" in csv_text and csv_text.splitlines()[0] == "Label,Original text,Type,Occurrences"
