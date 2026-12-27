"""HTML path: extraction models, Markdown conversion, metadata, and table repair."""
# Models and main-content extraction.
from .extract import extract, found_nothing, html_text
from .models import htmlsift, info as models_info, load as load_models, pulpie

# Markdown conversion and table handling.
from .extract import html_to_md, page_base, separate_tables, tidy_main_html
from .tables import is_layout_table

# Link cleanup and in-page noise removal.
from .extract import clean_url, drop_tocs, in_page, restore_card_links

# Table pruning repair.
from .restore import ATTR, restore as restore_tables, snapshot

__all__ = (
    # Models and main-content extraction.
    "htmlsift",            # Main-content selection model instance backed by htmlsift.
    "pulpie",              # Optional fallback main-content model instance.
    "load_models",         # Load the htmlsift model and the optional Pulpie fallback model.
    "models_info",         # Return the loaded model status for health and prefetch reporting.
    "extract",             # Return the page's main-content Markdown, extraction method, and metadata.
    "html_text",           # Return the visible text of static HTML with line breaks at block elements.
    "found_nothing",       # Return True when htmlsift's result is missing, uncertain, or tiny relative to the page.

    # Markdown conversion and table handling.
    "html_to_md",          # Tidy main-content HTML and convert it to Markdown.
    "tidy_main_html",      # Normalize main-content HTML before Markdown conversion.
    "page_base",           # Return the base URL from a page's <base href> or fall back to the page URL.
    "is_layout_table",     # Return True when a table is layout rather than data.
    "separate_tables",     # Insert blank lines between adjacent Markdown tables so they stay separate.

    # Link cleanup and in-page noise removal.
    "clean_url",           # Return an absolute URL with tracking parameters stripped, or None for unsupported schemes.
    "in_page",             # Return True when a link points to the same page, with or without a fragment.
    "drop_tocs",           # Remove in-page tables of contents that consist almost entirely of same-page links.
    "restore_card_links",  # Restore links on teaser headlines the model kept without their card URL.

    # Table pruning repair.
    "ATTR",                # Name of the temporary attribute used to track table elements during snapshot/restore.
    "snapshot",            # Tag and copy a tree's table elements so pruned structures can be restored later.
    "restore_tables",      # Restore missing cells and rows in data tables the model pruned.
)
