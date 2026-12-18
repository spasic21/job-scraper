from job_scraper.scrapers.workable import _description_html


def test_description_html_keeps_main_description():
    assert (
        _description_html({"description": "<p>Build APIs</p>"}) == "<p>Build APIs</p>"
    )


def test_description_html_combines_sections_in_order():
    html = _description_html(
        {
            "description": "<p>Build APIs</p>",
            "requirementsSection": "<ul><li>Python</li></ul>",
            "benefitsSection": "<p>Health</p>",
        }
    )

    assert html == (
        "<p>Build APIs</p>"
        "<h3>Requirements</h3><ul><li>Python</li></ul>"
        "<h3>Benefits</h3><p>Health</p>"
    )


def test_description_html_skips_missing_sections():
    assert _description_html({"requirementsSection": "<p>Go</p>"}) == (
        "<h3>Requirements</h3><p>Go</p>"
    )
    assert _description_html({}) == ""
