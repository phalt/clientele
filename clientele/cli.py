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
    import cicerone

    if url is not None:
        return cicerone.parse_url(url)
    if file is not None:
        return cicerone.parse_file(file)
    raise AssertionError("Must pass either a URL or a file")


def _prepare_spec(console, url: str | None = None, file: str | None = None):
    """The document, or None after printing why it can't be used."""
    import cicerone

    from clientele.generators.shared import utils

    try:
        spec = _load_openapi_spec(url=url, file=file)
    except (cicerone.UnsupportedVersionError, cicerone.ParseError) as error:
        console.log(f"[red]Can't read this document: {utils.terminal_text(str(error))}")
        return None
    title, api_version = utils.terminal_text(spec.info.title), utils.terminal_text(spec.info.version)
    console.log(f"Found API specification: {title} | version {api_version}")
    for problem in spec.problems[:MAX_PROBLEMS]:
        console.log(f"[yellow]Warning: {utils.terminal_text(str(problem))}")
    if len(spec.problems) > MAX_PROBLEMS:
        console.log(f"[yellow]Warning: {len(spec.problems) - MAX_PROBLEMS} more problems in this document")
    return spec


# How many mistakes in a document to print
MAX_PROBLEMS = 10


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


def scaffold_api(url, file, output, asyncio=False, regen=False, env_prefix=None, base_class=None):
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
def start_api(url, file, output, asyncio=False, regen=False, env_prefix=None, base_class=None):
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
        )


cli_group.add_command(version)
cli_group.add_command(start_api)

if __name__ == "__main__":
    cli_group()
