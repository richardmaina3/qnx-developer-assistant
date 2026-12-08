"""The page reader: one documentation page into its title, summary, sections and related links.

The pages are invented (helpkit.py) but shaped like the SDP's real ones. The reader must also survive the pages that
are not shaped like them: no title, no summary, no sections, markup that is never closed.
"""

import pytest

from helpkit import PAGES
from qnx_dev_assistant.qnx.docpage import Page, read_page

FUNCTION = "com.qnx.doc.neutrino.lib_ref/topic/f/frobsend.html"


@pytest.fixture(scope="module")
def frobsend():
    return read_page(PAGES[FUNCTION])


def test_a_function_page_gives_its_names_title_summary_and_the_books_own_name(frobsend):
    assert frobsend.title == "FrobSend(), FrobSend_r()"
    assert frobsend.names == ("FrobSend", "FrobSend_r")
    assert frobsend.summary == "Send a frob to a widget"
    assert frobsend.book == "Frob Library Reference"


def test_the_sections_come_in_page_order_and_the_text_before_them_is_the_introduction(frobsend):
    assert [heading for heading, _ in frobsend.sections] == ["Synopsis:", "Arguments:", "Library:", "Description:", "Returns:", "Errors:", "Classification:"]
    assert frobsend.intro == "Send a frob to a widget"


def test_a_code_block_keeps_its_line_breaks_and_indentation_and_loses_its_markup(frobsend):
    synopsis = frobsend.section("Synopsis")[1]
    assert synopsis == "#include <sys/frob.h>\n\nlong FrobSend( int wid,\n              const void* msg );"


def test_a_definition_list_reads_as_one_line_per_term(frobsend):
    arguments = frobsend.section("arguments")[1]
    assert arguments == "wid: The id of the widget, from widget_attach().\nmsg: What to send & how."


def test_a_table_reads_as_rows_with_cells_joined_by_bars_and_no_blank_lines_between_rows(frobsend):
    classification = frobsend.section("Classification")[1]
    assert classification == "Frob OS\n\nSafety: |\nCancellation point | Yes\nThread | Yes"


def test_the_related_links_are_kept_apart_from_the_text_and_the_parent_topic_is_not_one_of_them(frobsend):
    assert frobsend.related == [("WidgetAttach(), WidgetAttach_r()", "../w/widgetattach.html", "Attach to a widget"),
                                ("FrobWait()", "../f/frobwait.html", "Wait for a frob")]
    assert "Related" not in frobsend.text() and "Parent topic" not in frobsend.text() and "WidgetAttach()" not in frobsend.section("Classification")[1]


def test_a_section_is_found_ignoring_case_and_the_colon_or_by_the_start_of_its_heading(frobsend):
    assert frobsend.section("ERRORS")[0] == "Errors:" and frobsend.section("errors:")[0] == "Errors:"
    assert frobsend.section("Desc")[0] == "Description:"
    assert frobsend.section("Examples") is None and frobsend.section("") is None and frobsend.section("   ") is None


def test_an_exact_heading_wins_over_a_heading_that_merely_starts_with_the_same_letters():
    page = Page(sections=[("Output format:", "the long one"), ("Output:", "the short one")])
    assert page.section("Output") == ("Output:", "the short one") and page.section("output:") == ("Output:", "the short one")
    assert page.section("Output f") == ("Output format:", "the long one")


def test_a_section_with_no_heading_text_is_not_listed():
    page = read_page('<h1>T</h1><div class="section"><h2 class="title sectiontitle"></h2><p>orphan</p></div>'
                     '<div class="section"><h2 class="title sectiontitle">Real:</h2><p>kept</p></div>')
    assert [heading for heading, _ in page.sections] == ["Real:"]


def test_the_whole_text_has_each_section_under_its_heading_and_the_summary_only_once(frobsend):
    text = frobsend.text()
    assert text.count("Send a frob to a widget") == 1
    assert "\n\nErrors:\nEWIDGET: The widget is gone." in text and text.index("Synopsis:") < text.index("Errors:")


def test_a_guide_page_without_sections_is_its_introduction_with_its_table_and_list():
    page = read_page(PAGES["com.qnx.doc.neutrino.sys_arch/topic/ipc.html"])
    assert page.title == "Interprocess Communication (IPC)" and page.names == () and page.sections == []
    assert page.book == "Frob System Architecture" and page.summary == "How frobs travel between processes"
    assert page.intro == ("Frobs travel between processes by message passing.\n\nForms of IPC:\n\nService | Implemented in\nFrobs | Kernel\n\n- Pipes\n- Queues")


def test_a_utility_page_has_no_api_names_and_its_syntax_section_is_found_as_syntax():
    page = read_page(PAGES["com.qnx.doc.neutrino.utilities/topic/f/frobsend.html"])
    assert page.title == "frobsend()" or page.title == "frobsend"
    assert page.section("syntax")[1] == "frobsend [-v] widget" and page.section("Options")[1] == "-v: Verbose."


def test_a_page_with_no_h1_uses_its_title_tag_and_a_page_with_no_summary_uses_its_first_line():
    page = read_page(PAGES["com.qnx.doc.neutrino.prog/topic/odd.html"])
    assert page.title == "Odd page title" and page.summary == "Only a paragraph about gizmos." and page.sections == [] and page.book == ""


def test_an_empty_page_is_an_empty_result_not_an_error():
    assert read_page(PAGES["com.qnx.doc.neutrino.prog/topic/empty.html"]) == Page()
    assert read_page("") == Page() and read_page("   \n") == Page()


def test_markup_that_is_never_closed_still_gives_its_title_and_its_text():
    page = read_page(PAGES["com.qnx.doc.neutrino.prog/topic/broken.html"])
    assert page.title == "Broken page" and "unclosed gizmo paragraph" in page.intro   # the title stops where the body starts


@pytest.mark.parametrize("html", ["<", "<<<>>>", "<h1>", "<h1><span class='apiname'>", "<div class='related-links'><a href='x'>y", "&", "&#xZZ; &bogus;",
                                  "<table><td>a<td>b</table></table>", "<pre><pre></pre>", "<h2 class='sectiontitle'>", "\x00\x01<p>text\x02</p>"])
def test_garbage_never_raises(html):
    assert isinstance(read_page(html), Page)


def test_script_style_and_navigation_are_not_text():
    html = "<html><body><h1>T</h1><script>var secret = 1;</script><style>p {x}</style><nav>menu items</nav><p>real text</p></body></html>"
    page = read_page(html)
    assert page.intro == "real text" and "secret" not in page.text() and "menu" not in page.text()


def test_only_the_first_h1_is_the_title_and_character_references_are_decoded():
    page = read_page("<h1>A &amp; B</h1><h1>Second</h1><p>x&nbsp;y &lt;z&gt; caf&eacute;</p>")
    assert page.title == "A & B" and page.intro.startswith("Second") and "x y <z> café" in page.intro   # a second h1 is just text


def test_a_heading_that_is_not_a_section_title_stays_in_the_text():
    page = read_page("<h1>T</h1><h2>A sub-heading</h2><p>body</p>")
    assert page.sections == [] and "A sub-heading" in page.intro and "body" in page.intro


def test_the_book_comes_from_the_third_part_of_the_subject_and_is_empty_when_there_are_fewer():
    assert read_page('<meta name="DC.subject" content="a, b, Some Book, d"><h1>T</h1>').book == "Some Book"
    assert read_page('<meta name="DC.subject" content="a, b"><h1>T</h1>').book == ""
    assert read_page('<meta name="DC.subject" content="a, b, , d"><h1>T</h1>').book == ""
