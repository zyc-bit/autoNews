from __future__ import annotations

from datetime import UTC, datetime

from autonews.fetchers import parse_anthropic_news_records


def test_parse_anthropic_news_records():
    html = """
    <a href="/news/example-post" class="card">
      <h2 class="PublicationList-module-scss-module__title">Example &amp; Update</h2>
      <p>Short summary for researchers.</p>
      <time class="PublicationList-module-scss-module__date">Jul 2, 2026</time>
    </a>
    <a href="/news/example-post" class="duplicate">
      <h2 class="PublicationList-module-scss-module__title">Duplicate</h2>
      <time>Jul 2, 2026</time>
    </a>
    """

    records = parse_anthropic_news_records(
        html,
        since=datetime(2026, 7, 1, tzinfo=UTC),
    )

    assert len(records) == 1
    assert records[0].title == "Example & Update"
    assert records[0].summary == "Short summary for researchers."
    assert records[0].url == "https://www.anthropic.com/news/example-post"
    assert records[0].source == "Anthropic News"
    assert records[0].source_type == "anthropic_news"
    assert records[0].published_at == datetime(2026, 7, 2, tzinfo=UTC)
