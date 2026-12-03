from scholia import citations as c

D = dict(id=1, authors="Smith, John A.\nDoe, Jane", year="2020", title="Student engagement online",
         venue="Journal of Education", volume="12", issue="3", pages="45-67", doi="10.1000/xyz123")


def test_apa():
    assert c.format_ref(D, "apa") == ("Smith, J. A., & Doe, J. (2020). Student engagement online. "
                                       "*Journal of Education*, *12*(3), 45–67. https://doi.org/10.1000/xyz123")


def test_harvard_and_ieee():
    assert c.format_ref(D, "harvard").startswith("Smith, J.A. and Doe, J. (2020) 'Student engagement online'")
    assert c.format_ref(D, "ieee", 4).startswith("[4] J. A. Smith and J. Doe, “Student engagement online,”")


def test_intext():
    assert c.intext(D, "apa") == "(Smith & Doe, 2020)"
    t = dict(D, authors="A One\nB Two\nC Three")
    assert c.intext(t, "apa") == "(One et al., 2020)"
    assert c.intext(t, "harvard") == "(One, Two and Three, 2020)"


def test_missing_data_never_invented():
    d = dict(id=2, title="Orphan paper", authors="", year="")
    assert "n.d." in c.format_ref(d, "apa")
    assert c.completeness(d) == ["authors", "year", "journal"]


def test_book_and_sorting():
    b = dict(id=3, authors="Adams, Zed", year="2019", title="Methods", venue="OUP", kind="book")
    assert c.format_ref(b, "apa") == "Adams, Z. (2019). *Methods*. OUP."
    refs = c.reference_list([D, b], "apa")
    assert refs[0].startswith("Adams") and refs[1].startswith("Smith")
