from __future__ import annotations

import keyword
import re
import sys
import textwrap

try:
    import click
except ImportError:
    print("The clientele CLI requires additional dependencies.\nInstall them with: pip install 'clientele[cli]'")
    sys.exit(1)

from clientele import settings

CLIENTELE_HEADER = r"""
   ___ _ _            _       _
  / __\ (_) ___ _ __ | |_ ___| | ___
 / /  | | |/ _ \ '_ \| __/ _ \ |/ _ \
/ /___| | |  __/ | | | ||  __/ |  __/
\____/|_|_|\___|_| |_|\__\___|_|\___|
""".strip("\n")


def _load_openapi_spec(url: str | None = None, file: str | None = None):
    """
    Load OpenAPI spec from URL or file using cicerone's parsers, normalizing
    OpenAPI 3.1 schemas for cicerone compatibility when needed.

    Normalization must happen BEFORE parsing with cicerone to avoid validation errors
    on OpenAPI 3.1 features like type arrays (e.g., type: ['string', 'null']).

    Note: This function only normalizes OpenAPI 3.x specs. Swagger 2.x specs are
    parsed as-is, and _prepare_spec rejects them.
    """
    import json
    import pathlib

    import yaml
    from cicerone import parse as cicerone_parse

    from clientele.generators.cicerone_compat import normalize_openapi_31_spec

    def with_string_keys(node):
        # YAML reads an unquoted response code (`200:`) as a number, but OpenAPI keys are strings
        if isinstance(node, dict):
            return {str(key): with_string_keys(value) for key, value in node.items()}
        if isinstance(node, list):
            return [with_string_keys(item) for item in node]
        return node

    assert url or file, "Must pass either a URL or a file"

    if url is not None:
        # For URLs, we need to fetch and parse the content first
        import urllib.request

        with urllib.request.urlopen(url) as response:
            content = response.read().decode("utf-8")

        # Try to determine format from URL or content
        if url.endswith((".yaml", ".yml")):
            spec_dict = yaml.safe_load(content)
        else:
            # Try JSON first, fall back to YAML
            try:
                spec_dict = json.loads(content)
            except json.JSONDecodeError:
                spec_dict = yaml.safe_load(content)
    elif file is not None:
        # Read file content
        file_path = pathlib.Path(file)
        content = file_path.read_text(encoding="utf-8")

        # Parse based on file extension
        if file_path.suffix.lower() in [".yaml", ".yml"]:
            spec_dict = yaml.safe_load(content)
        else:
            spec_dict = json.loads(content)
    else:  # pragma: no cover - guarded by the assert above
        raise AssertionError("Must pass either a URL or a file")

    spec_dict = with_string_keys(spec_dict)
    if isinstance(info := spec_dict.get("info"), dict) and "version" in info:
        # YAML also reads an unquoted `version: 1.0` as a number
        info["version"] = str(info["version"])

    # Only normalize if this is OpenAPI 3.x (not Swagger 2.x)
    # Check for 'openapi' field to identify OpenAPI 3.x specs
    if "openapi" in spec_dict:
        # Normalize OpenAPI 3.1 features before parsing with cicerone
        normalized_spec_dict = normalize_openapi_31_spec(spec_dict)
    else:
        # Swagger 2.x or other format - parse as-is
        normalized_spec_dict = spec_dict

    # Parse with cicerone
    return cicerone_parse.parse_spec_from_dict(normalized_spec_dict)


def _prepare_spec(console, url: str | None = None, file: str | None = None):
    from clientele.generators.shared import utils

    spec = _load_openapi_spec(url=url, file=file)
    title, api_version = utils.terminal_text(spec.info.title), utils.terminal_text(spec.info.version)
    console.log(f"Found API specification: {title} | version {api_version}")
    major, _, _ = str(spec.version).partition(".")
    if "swagger" in spec.raw and "openapi" not in spec.raw:
        # cicerone gives a document without `openapi` the version 3.0.0, but it doesn't convert Swagger 2.0
        console.log("[red]Clientele only supports OpenAPI version 3.0.0 and up, and this is a Swagger 2.0 document")
        return None
    if major and int(major) < 3:
        console.log(f"[red]Clientele only supports OpenAPI version 3.0.0 and up, and you have {spec.version}")
        return None
    return spec


@click.group()
def cli_group():
    pass


cli_group.help = textwrap.dedent(f"""\
\b
{CLIENTELE_HEADER}

⚜️ Clientele is a comprehensive framework for building and maintaining API Integrations.

🔢 Version {settings.VERSION}

📚 Read the docs: https://docs.clientele.dev

🐙 Contribute on GitHub: https://github.com/phalt/clientele

""").strip("\n")


@click.command()
def version():
    """
    Print the current version of Clientele
    """
    from clientele import settings

    print(f"clientele {settings.VERSION}")


def generate_basic(output):
    """
    Generate a "basic" file structure, no code.
    """
    from rich.console import Console

    from clientele.generators.basic.generator import BasicGenerator

    console = Console()

    console.log(f"Generating basic client at {output}...")

    generator = BasicGenerator(output_dir=output)

    generator.generate()


def scaffold_api(url, file, output, asyncio=False, regen=False, env_prefix=None, base_class=None, limits=None):
    """
    Scaffold an API client from an OpenAPI schema.
    """
    from rich.console import Console

    console = Console()

    from clientele.generators.api.generator import APIGenerator

    spec = _prepare_spec(console=console, url=url, file=file)
    if not spec:
        sys.exit(1)
    generator = APIGenerator(
        spec=spec,
        asyncio=asyncio,
        regen=regen,
        output_dir=output,
        url=url,
        file=file,
        env_prefix=env_prefix,
        base_class=base_class,
        limits=limits,
    )
    if generator.prevent_accidental_regens():
        generator.generate()
        console.log("\n[green]⚜️ client generated! ⚜️ \n")


def _validate_env_prefix(ctx, param, value):
    if value is not None and not re.fullmatch(r"[A-Za-z0-9_]*", value):
        raise click.BadParameter("may only contain letters, digits and underscores")
    return value


def _validate_base_class(ctx, param, value):
    # A dotted path `module.attr`; it's imported by the generated schemas.py, not at generation time
    if value is None:
        return value
    parts = value.split(".")
    if len(parts) < 2 or not all(part.isidentifier() and not keyword.iskeyword(part) for part in parts):
        raise click.BadParameter("must be a dotted path to a class, e.g. my_app.models.Base")
    return value


@click.command()
@click.option("-u", "--url", help="URL to openapi schema (URL)", required=False)
@click.option("-f", "--file", help="Path to openapi schema (json or yaml file)", required=False)
@click.option("-o", "--output", help="Directory for the generated client", required=True)
@click.option("-a", "--asyncio", is_flag=True, help="Generate async client")
@click.option("-r", "--regen", is_flag=True, help="Regenerate client")
@click.option(
    "--env-prefix",
    default=None,
    callback=_validate_env_prefix,
    help='Environment variable prefix for the generated Config (default: the output directory name, e.g. MY_CLIENT_). Pass "" for no prefix.',  # noqa: E501
)
@click.option(
    "--base-class",
    default=None,
    callback=_validate_base_class,
    help="Dotted path to a pydantic.BaseModel subclass for generated models to inherit from, e.g. my_app.models.Base",
)
@click.option(
    "--limits/--no-limits",
    default=None,
    help="Whether the client checks the limits in the schema, such as maxLength (default: no)",
)
def start_api(url, file, output, asyncio=False, regen=False, env_prefix=None, base_class=None, limits=None):
    """
    Set up a new API Client

    -o / --output: Directory for the generated client

    If -u / --url or -f / --file is provided, generates the client from the OpenAPI schema.
    Otherwise, creates a basic scaffold.

    if -a / --asyncio is provided, generates an async client.

    if -r / --regen is provided, regenerates the client even if files exist.

    --env-prefix sets the environment variable prefix the generated Config reads
    (default: the output directory name, e.g. MY_CLIENT_BASE_URL). Pass "" for none.
    Only used when config.py is created; an existing config.py is never overwritten.

    --base-class makes generated models subclass the given class (a pydantic.BaseModel
    subclass, e.g. my_app.models.Base) instead of pydantic.BaseModel. Enums and list
    models are unchanged.

    --limits makes the client check the limits of strings, numbers and arrays in the schema,
    such as maxLength and minimum, in requests and in responses. --no-limits is the default.
    """
    if not url and not file:
        # No schema provided, generate basic scaffold
        generate_basic(output=output)
    else:
        # Schema provided, generate full client
        scaffold_api(
            url=url,
            file=file,
            output=output,
            asyncio=asyncio,
            regen=regen,
            env_prefix=env_prefix,
            base_class=base_class,
            limits=limits,
        )


cli_group.add_command(version)
cli_group.add_command(start_api)

if __name__ == "__main__":
    cli_group()
