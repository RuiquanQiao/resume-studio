from core.chat import _result_preview


def test_a_results_first_line_keeps_its_indent():
    assert _result_preview("\n  \n     1  one\n     2  two\n\n") == "     1  one\n     2  two"
    assert _result_preview("") == "" and _result_preview(None) == ""
