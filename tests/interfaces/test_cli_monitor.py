from virtual_surgeon.interfaces.cli.monitor import format_report


def test_the_report_reads_as_one_block_per_agent():
    text = format_report({
        "consultant": {"turns": 4, "calls": 5, "total_ms_p50": 2100, "total_ms_p95": 9800, "first_chunk_ms_p50": 450,
                       "max_turn_fill": 0.62, "empty_replies": 1, "errors": 0,
                       "findings": {"deviation:reassurance": 2, "hallucination:ungrounded_number": 1}},
    })
    assert "consultant" in text and "4 turns" in text and "p50 2.1 s" in text and "p95 9.8 s" in text
    assert "62% of the turn limit" in text and "1 empty" in text
    assert "deviation:reassurance  2" in text


def test_an_empty_report_says_so():
    assert "No agent activity" in format_report({})
