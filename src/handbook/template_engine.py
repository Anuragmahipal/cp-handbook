from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from handbook.renderers import filters

TEMPLATE_DIR = Path(__file__).parent / "templates"
"""Part of the package, so that they're there once it's installed."""

env = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    trim_blocks=True,
    lstrip_blocks=True,
)

# Reusable rendering helpers (handbook.renderers.filters), available to every
# template under the same name they're defined with. Registering them here,
# once, is what makes them "reusable" rather than reimplemented per template.
env.filters.update(
    {
        "yaml_string": filters.yaml_string,
        "yaml_entry": filters.yaml_entry,
        "blockquote": filters.blockquote,
        "editable_block": filters.editable_block,
        "mermaid_escape": filters.mermaid_escape,
        "status_emoji": filters.status_emoji,
        "difficulty_emoji": filters.difficulty_emoji,
        "platform_emoji": filters.platform_emoji,
        "format_dt": filters.format_dt,
        "format_minutes": filters.format_minutes,
    }
)


def render(template_name: str, **kwargs) -> str:
    template = env.get_template(template_name)
    return template.render(**kwargs)
