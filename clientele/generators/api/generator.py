import os
import pathlib
import shutil
import subprocess
import typing
from os import path

from cicerone.spec import openapi_spec as cicerone_openapi_spec
from rich import console as rich_console

from clientele import generators, settings
from clientele.generators.api import clients, writer
from clientele.generators.shared import schemas, utils

console = rich_console.Console()


def find_ruff_bin() -> typing.Optional[str]:
    """
    Return the path to the ruff binary installed with `clientele[cli]`,
    falling back to the first `ruff` on `PATH`, or `None` if neither exists.
    """
    try:
        import ruff

        return ruff.find_ruff_bin()
    except (ImportError, FileNotFoundError):
        return shutil.which("ruff")


# Whether a generated client checks the limits of its document, if there is no `--limits` or `--no-limits`
DEFAULT_LIMITS = False


class APIGenerator(generators.Generator):
    """
    The API Clientele generator.

    Produces a decorator-based Python HTTP Client library using the clientele runtime.
    """

    spec: cicerone_openapi_spec.OpenAPISpec
    asyncio: bool
    regen: bool
    schemas_generator: schemas.SchemasGenerator
    clients_generator: clients.ClientsGenerator
    output_dir: str
    file: typing.Optional[str]
    url: typing.Optional[str]

    def __init__(
        self,
        spec: cicerone_openapi_spec.OpenAPISpec,
        output_dir: str,
        asyncio: bool,
        regen: bool,
        url: typing.Optional[str],
        file: typing.Optional[str],
        env_prefix: typing.Optional[str] = None,
        base_class: typing.Optional[str] = None,
        limits: typing.Optional[bool] = None,
    ) -> None:
        self.schemas_generator = schemas.SchemasGenerator(
            spec=spec,
            output_dir=output_dir,
            writer=writer,
            base_class=base_class,
            use_limits=DEFAULT_LIMITS if limits is None else limits,
        )
        self.clients_generator = clients.ClientsGenerator(
            spec=spec,
            output_dir=output_dir,
            schemas_generator=self.schemas_generator,
            asyncio=asyncio,
        )
        self.spec = spec
        self.asyncio = asyncio
        self.regen = regen
        self.output_dir = output_dir
        self.file = file
        self.url = url
        self.base_class = base_class
        # None is `DEFAULT_LIMITS`
        self.limits_option = limits
        # None derives the prefix from the output directory; "" turns it off
        self.env_prefix_option = env_prefix
        self.env_prefix = utils.default_env_prefix(output_dir) if env_prefix is None else env_prefix
        # The api generator only needs client, config, and schemas (no http.py)
        self.file_name_writer_tuple = (
            ("config.py", "config_py.jinja2", writer.write_to_config),
            ("client.py", "client_py.jinja2", writer.write_to_client),
            ("schemas.py", "schemas_py.jinja2", writer.write_to_schemas),
        )

    def _env_prefix_arg(self) -> str:
        if self.env_prefix_option is None:
            return ""
        prefix = self.env_prefix_option or '""'
        return f" --env-prefix {prefix}"

    def _limits_arg(self) -> str:
        if self.limits_option is None:
            return ""
        return " --limits" if self.limits_option else " --no-limits"

    def generate_templates_files(self) -> None:
        client_project_directory_path = utils.get_client_project_directory_path(output_dir=self.output_dir)

        # Extract base_url from OpenAPI spec servers
        base_url = "http://localhost"
        if self.spec.servers and len(self.spec.servers) > 0:
            base_url = self.spec.servers[0].url
            console.log(f"[cyan]Detected base URL from spec: {utils.terminal_text(base_url)}[/cyan]")

        writer.write_to_init(output_dir=self.output_dir)
        for (
            client_file,
            client_template_file,
            write_func,
        ) in self.file_name_writer_tuple:
            file_path = pathlib.Path(self.output_dir) / client_file
            if file_path.exists():
                if client_file == "config.py":  # do not replace config.py if exists
                    continue
                os.remove(file_path)
            template = writer.templates.get_template(client_template_file)
            content = template.render(
                client_project_directory_path=client_project_directory_path,
                base_url=utils.string_literal(base_url),
                env_prefix=self.env_prefix,
                base_class=self.base_class,
                has_event_classes=self.clients_generator.item_types.has_event_classes,
                use_limits=self.schemas_generator.use_limits,
            )
            write_func(content, output_dir=self.output_dir)
        # Manifest file
        manifest_file = pathlib.Path(self.output_dir) / "MANIFEST.md"
        if manifest_file.exists():
            os.remove(manifest_file)
        template = writer.templates.get_template("manifest.jinja2")
        generate_command = f"{f'-u {utils.url_without_secrets(self.url)}' if self.url else ''}{f'-f {self.file}' if self.file else ''} -o {self.output_dir} {'--asyncio' if self.asyncio else ''} --regen{self._env_prefix_arg()}{self._limits_arg()}{f' --base-class {self.base_class}' if self.base_class else ''}"  # noqa
        content = (
            template.render(
                api_version=utils.one_line(self.spec.info.version) if self.spec.info else "N/A",
                openapi_version=utils.one_line(str(self.spec.version)),
                clientele_version=settings.VERSION,
                command=generate_command,
            )
            + "\n"
        )
        writer.write_to_manifest(content, output_dir=self.output_dir)
        # pyproject.toml file
        pyproject_file = pathlib.Path(self.output_dir) / "pyproject.toml"
        if pyproject_file.exists():
            # Do not replace existing pyproject.toml if it exists
            pass
        else:
            template = writer.templates.get_template("pyproject.toml.jinja2")
            content = template.render()
            writer.write_to_pyproject(content, output_dir=self.output_dir)

    def prevent_accidental_regens(self) -> bool:
        if path.exists(self.output_dir):
            if not self.regen:
                console.log("[red]WARNING! If you want to regenerate, please pass --regen")
                return False
        return True

    def format_client(self) -> None:
        ruff_bin = find_ruff_bin()
        if ruff_bin is None:
            console.log("[yellow]Warning: Ruff not found, skipping formatting")
            return
        # Resolve the path to ensure it's absolute and normalized
        resolved_dir = str(pathlib.Path(self.output_dir).resolve())
        try:
            # First, format the code
            subprocess.run([ruff_bin, "format", resolved_dir], check=True, capture_output=True, text=True)
            # Then, fix auto-fixable linting issues
            subprocess.run([ruff_bin, "check", "--fix", resolved_dir], check=True, capture_output=True, text=True)
        except subprocess.CalledProcessError as e:
            # Sanitize stderr to prevent log injection
            error_msg = str(e.stderr).replace("\n", " ").replace("\r", " ")[:200]
            console.log(f"[yellow]Warning: Ruff formatting failed: {error_msg}")
        except FileNotFoundError:
            console.log("[yellow]Warning: Ruff not found, skipping formatting")

    def generate(self) -> None:
        self.generate_templates_files()
        self.schemas_generator.generate_schema_classes()
        self.clients_generator.generate_paths()
        self.schemas_generator.write_helpers()
        writer.flush_buffers()  # Write all buffered content at once
        self.format_client()
