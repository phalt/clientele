"""Generates the client.py file for the api generator."""

import collections
import dataclasses
import typing

import cicerone
import pydantic
from rich import console as rich_console

from clientele.generators.api import streams, writer
from clientele.generators.shared import schemas, utils

console = rich_console.Console()

# Template used for each HTTP method when rendering client functions
METHOD_TEMPLATE_MAP = {
    "get": "api_get_method.jinja2",
    "delete": "api_get_method.jinja2",
    "post": "api_post_method.jinja2",
    "put": "api_post_method.jinja2",
    "patch": "api_post_method.jinja2",
}

# Arguments that the runtime gives a meaning to. A parameter with one of these names gets another
# name in Python. Path parameters are read before `query` and `data`, so they can use both.
RESERVED_QUERY_ARGUMENTS = frozenset({"result", "response", "data", "query", "self"})
RESERVED_PATH_ARGUMENTS = frozenset({"result", "response", "self"})

# The content types, apart from JSON, that the runtime encodes from a model
FORM_CONTENT_TYPES = ("application/x-www-form-urlencoded", "multipart/form-data")

# A `2XX` response in a response_map with other responses is written out as these codes
SUCCESS_CODES = ("200", "201", "202", "203", "204", "205", "206")

# The body of a response that has a content type and no schema
NO_SCHEMA = cicerone.Schema.model_validate({"type": "object", "properties": {"data": {"type": "object"}}})


@dataclasses.dataclass(frozen=True)
class Operation:
    """An operation of the document that gets at least one function."""

    endpoint: cicerone.Endpoint
    func_name: str
    responses: streams.Responses


# The stream that a function reads, or None, and the other arguments of its template
Function = tuple[typing.Optional[streams.StreamResponse], dict[str, typing.Any]]


class ParametersResponse(pydantic.BaseModel):
    # Parameters that need to be passed in the URL query
    query_args: dict[str, str]
    # Parameters that need to be passed as variables in the function
    path_args: dict[str, str]
    # Parameters that are needed in the headers object
    headers_args: dict[str, str]
    # Mapping from sanitized Python name to original API parameter name
    param_name_map: dict[str, str] = {}
    # Keys (from path_args/query_args) that are optional. Tracked explicitly rather than
    # sniffed from the type string, since aliased query args wrap their type in
    # `typing.Annotated[...]`, which would otherwise hide a `typing.Optional[` prefix.
    optional_keys: set[str] = set()

    def get_required_args_as_string(self) -> str:
        """Get only required parameters (those not in optional_keys)."""
        args = list(self.path_args.items()) + list(self.query_args.items())
        required_args = [f"{k}: {v}" for k, v in args if k not in self.optional_keys]
        return ", ".join(required_args) if required_args else ""

    def get_optional_args_as_string(self) -> str:
        """Get only optional parameters (those in optional_keys)."""
        args = list(self.path_args.items()) + list(self.query_args.items())
        optional_args = [f"{k}: {v} = None" for k, v in args if k in self.optional_keys]
        return ", ".join(optional_args) if optional_args else ""


class ClientsGenerator:
    """
    Handles all the content generated in the client.py file for the api generator.
    This generates decorator-based client functions instead of traditional functions.
    """

    results: dict[str, int]
    spec: cicerone.OpenAPI
    output_dir: str
    schemas_generator: schemas.SchemasGenerator
    # Status codes per generated function, used to build response_map arguments
    function_and_status_codes_bundle: dict[str, dict[str, str]]

    def __init__(
        self,
        spec: cicerone.OpenAPI,
        output_dir: str,
        schemas_generator: schemas.SchemasGenerator,
        asyncio: bool,
    ) -> None:
        self.spec = spec
        self.output_dir = output_dir
        self.results = collections.defaultdict(int)
        self.schemas_generator = schemas_generator
        self.asyncio = asyncio
        self.function_and_status_codes_bundle = {}
        self.function_names: set[str] = set()
        self.operations = self._read_operations()
        self.item_types = streams.ItemTypes(
            spec=spec,
            schemas_generator=schemas_generator,
            streams=[each.responses.stream for each in self.operations if each.responses.stream is not None],
        )

    def _read_operations(self) -> list[Operation]:
        """Find the operations, and give each one the name of its function."""
        operations = []
        for endpoint in self.spec.operations():
            method = endpoint.method.lower()
            if method not in METHOD_TEMPLATE_MAP:
                continue
            func_name = utils.get_func_name(endpoint.operation, endpoint.path)
            if func_name in self.function_names:
                # Another operation has this name, e.g. GET and POST of one path with no operationId
                func_name = utils.unique_name(f"{func_name}_{method}", self.function_names)
            self.function_names.add(func_name)

            # Handle missing responses (OpenAPI spec violation, but handle gracefully)
            if not endpoint.operation.responses:
                console.log(f"[yellow]Warning: Operation {func_name} has no responses defined, it returns None")
            responses = streams.read_responses(self.spec, endpoint.operation.responses)
            operations.append(Operation(endpoint=endpoint, func_name=func_name, responses=responses))
        return operations

    def generate_paths(self) -> None:
        # Check if the spec has paths
        if not self.spec.paths:
            console.log("No paths found in spec, skipping client generation...")
            return

        self.item_types.write_postponed()
        functions = [function for operation in self.operations for function in self._read_functions(operation)]
        # The class of a stream item gets a name that no other class has, so it is written after all of those
        for stream, arguments in functions:
            self._write_function(stream, arguments)
        console.log(f"Generated {self.results['get']} GET methods...")
        console.log(f"Generated {self.results['post']} POST methods...")
        console.log(f"Generated {self.results['put']} PUT methods...")
        console.log(f"Generated {self.results['patch']} PATCH methods...")
        console.log(f"Generated {self.results['delete']} DELETE methods...")

    def _parameter_type(self, parameter: cicerone.Parameter) -> str:
        if parameter.schema_ is None and parameter.content:
            # Serialized by a media type, such as JSON in a query string. The caller must encode it.
            return "str"
        return utils.get_type(parameter.schema_, self.spec)

    def generate_parameters(self, parameters: list[cicerone.Parameter], has_body: bool = False) -> ParametersResponse:
        param_keys = set()
        query_args = {}
        path_args = {}
        headers_args = {}
        param_name_map = {}  # Maps sanitized name to original name
        optional_keys: set[str] = set()
        for param in parameters:
            if not param.name:
                ref = utils.terminal_text(param.ref or "with no name")
                console.log(f"[yellow]Warning: parameter {ref} can't be used, skipping it")
                continue
            # Sanitize the parameter name to be a valid Python identifier
            original_name, in_ = param.name, param.in_
            clean_key = utils.snake_case_prop(original_name)
            if in_ in ("query", "path"):
                reserved = RESERVED_QUERY_ARGUMENTS if in_ == "query" else RESERVED_PATH_ARGUMENTS
                if clean_key in reserved or (has_body and clean_key == "data"):
                    clean_key = f"{clean_key}_"
                # Different API names can give the same Python name, e.g. "created" and "created<"
                clean_key = utils.unique_name(clean_key, param_keys)
                param_keys.add(clean_key)
                # Store mapping from sanitized to original name
                param_name_map[clean_key] = original_name
            required = param.required or in_ != "query"
            if in_ == "query":
                # URL query string values
                param_type = utils.resolve_forward_refs_for_client(self._parameter_type(param))
                if not required:
                    param_type = f"typing.Optional[{utils.strip_none_from_type(param_type)}]"
                    optional_keys.add(clean_key)
                if clean_key != original_name:
                    # The sanitized Python name differs from the name the API expects, so
                    # record it via Query(alias=...) to keep the request sent with the correct
                    # wire-format name (see clientele.api.request_context.query_alias_map).
                    alias = utils.string_literal(original_name)
                    param_type = f"typing.Annotated[{param_type}, clientele_api.Query(alias={alias})]"
                query_args[clean_key] = param_type
            elif in_ == "path":
                # Function arguments
                param_type = utils.resolve_forward_refs_for_client(self._parameter_type(param))
                if required:
                    path_args[clean_key] = param_type
                else:
                    param_type = utils.strip_none_from_type(param_type)
                    path_args[clean_key] = f"typing.Optional[{param_type}]"
                    optional_keys.add(clean_key)
            elif in_ == "header":
                # Header object arguments
                headers_args[param.name] = self._parameter_type(param)
        return ParametersResponse(
            query_args=query_args,
            path_args=path_args,
            headers_args=headers_args,
            param_name_map=param_name_map,
            optional_keys=optional_keys,
        )

    def get_response_class_names(self, responses: streams.ResponsesByCode, func_name: str) -> list[str]:
        """
        Generates a list of response class for this operation.
        For each response found, also generate the schema by calling
        the schema generator.
        Returns a list of names of the classes generated.
        """
        status_code_map: dict[str, str] = {}
        response_classes = []
        for status_code, details in self._typed_responses(responses).items():
            # Handle responses without content (e.g., 204 No Content)
            if not details.content:
                # For no-content responses, use None as the response type
                status_code_map[status_code] = "None"
                # Don't add None to response_classes list as it's not a schema class
                continue

            for media_type, content in details.content.items():
                # Skip if no schema is defined (e.g., only examples)
                if content.schema_ is None:
                    console.log(
                        f"[yellow]Warning: Response {utils.terminal_text(status_code)} has no schema, using typing.Any"
                    )
                    class_name = utils.class_name_titled(func_name + status_code + "Response")
                    # Generate a minimal schema with Any type
                    self.schemas_generator.make_schema_class(
                        func_name + status_code + "Response",
                        schema=NO_SCHEMA,
                    )
                    status_code_map[status_code] = class_name
                    response_classes.append(class_name)
                    continue

                schema = utils.usable_schema(content.schema_, self.spec)
                if component := utils.component_class(schema.ref, self.spec):
                    # The schema generator generates components later
                    class_name = component
                elif schema.title:
                    # This usually means we have an object that isn't
                    # $ref so we need to create the schema class here
                    class_name = utils.class_name_titled(schema.title)
                    self.schemas_generator.make_schema_class(class_name, schema=schema, inline=True)
                else:
                    # At this point we're just making things up!
                    # It is likely it isn't an object it is just a simple response.
                    class_name = utils.class_name_titled(func_name + status_code + "Response")
                    # We need to generate the class at this point because it does not exist
                    # Pass the schema directly - make_schema_class knows how to handle arrays
                    self.schemas_generator.make_schema_class(
                        func_name + status_code + "Response",
                        schema=schema,
                        inline=True,
                    )
                if "json" in media_type or status_code not in status_code_map:
                    status_code_map[status_code] = class_name
                response_classes.append(class_name)
        self.function_and_status_codes_bundle[func_name] = status_code_map
        if self.get_response_map(func_name):
            self._wrap_plain_types(status_code_map, response_classes, func_name)
        # Use set to deduplicate, then sorted for consistent ordering
        return sorted(set(response_classes))

    def _typed_responses(self, responses: streams.ResponsesByCode) -> dict[str, cicerone.Response]:
        """
        Select the responses that the function returns, keyed by status code or `2XX`.

        A response_map key is one status code, so `default`, `4XX` and `5XX` errors can't be in it.
        They raise an exception, which holds the response. `default` is the success response when
        there isn't a 2xx code.
        """
        followed = {code: utils.follow(response, self.spec) for code, response in responses.items()}
        if len(followed) <= 1:
            return followed
        has_success = any(code.startswith("2") for code in followed)
        typed = {}
        for code, details in followed.items():
            code = code.upper()
            if code == "DEFAULT" and not has_success:
                code = "2XX"
            if code.isdigit() or code == "2XX":
                typed[code] = details
        return typed

    def _wrap_plain_types(self, status_code_map: dict[str, str], response_classes: list[str], func_name: str) -> None:
        """
        A response_map needs a model for each status code, so wrap enums, and components that are
        plain types such as `UserId = uuid.UUID`, in a `RootModel`.
        """
        for status_code, class_name in status_code_map.items():
            if class_name in self.schemas_generator.plain_types:
                wrapper = utils.class_name_titled(func_name + status_code + "Response")
                if wrapper == class_name:
                    wrapper = f"{class_name}Model"
                self.schemas_generator.write_root_model(wrapper, class_name)
                status_code_map[status_code] = wrapper
                response_classes[:] = [wrapper if name == class_name else name for name in response_classes]

    def get_input_class_names(self, request_body: cicerone.RequestBody, func_name: str) -> list[str]:
        """
        Generates a list of input class for this operation, without duplicates.
        """
        names = [
            self.schemas_generator.input_class_name(
                utils.usable_schema(content.schema_, self.spec), func_name, encoding
            )
            for encoding, content in request_body.content.items()
        ]
        return list(dict.fromkeys(names))

    def generate_response_types(self, responses: streams.ResponsesByCode, func_name: str) -> str:
        response_class_names = self.get_response_class_names(responses=responses, func_name=func_name)
        union_items = [f"schemas.{r}" for r in response_class_names]
        if response_class_names and self._no_content_success_codes(func_name):
            # A 2xx without a body (e.g. 204) mixed with content responses returns None
            union_items.append("None")
        if len(union_items) > 1:
            return utils.union_for_py_ver(union_items)
        elif len(response_class_names) == 0:
            return "None"
        else:
            return f"schemas.{response_class_names[0]}"

    @staticmethod
    def _content_type(request_body: cicerone.RequestBody) -> typing.Optional[str]:
        """
        The content type to send a request body with, or None for JSON.

        A function sends one content type, so JSON is used if the operation accepts it, and the
        first one in the document if not.
        """
        content = request_body.content
        if not content or any(
            ("json" in media_type or "*" in media_type) and not streams.has_only_item_schema(details)
            for media_type, details in content.items()
        ):
            return None
        return next(iter(content))

    def generate_input_types(
        self, request_body: cicerone.RequestBody, func_name: str, content_type: typing.Optional[str] = None
    ) -> str:
        content = request_body.content
        if content_type is not None:
            if not content_type.startswith(FORM_CONTENT_TYPES) or streams.has_only_item_schema(content[content_type]):
                # The runtime sends any other content as it is, so the caller must encode it
                return utils.union_for_py_ver(["str", "bytes"])
            content = {content_type: content[content_type]}
        content = {
            media_type: details for media_type, details in content.items() if not streams.has_only_item_schema(details)
        }
        request_body = request_body.model_copy(update={"content": content})
        input_class_names = self.get_input_class_names(request_body, func_name=func_name)
        for input_class in input_class_names:
            if input_class not in self.schemas_generator.schemas.keys():
                # It doesn't exist! Generate the schema for it
                self.schemas_generator.generate_input_class(request_body, func_name=func_name, input_class=input_class)
        if len(input_class_names) > 1:
            return utils.union_for_py_ver([f"schemas.{r}" for r in input_class_names])
        elif len(input_class_names) == 0:
            return "None"
        else:
            return f"schemas.{input_class_names[0]}"

    def _no_content_success_codes(self, func_name: str) -> set[str]:
        """2xx status codes of this operation that have no response body (e.g. 204)."""
        status_codes = self.function_and_status_codes_bundle.get(func_name, {})
        return {code for code, schema in status_codes.items() if schema == "None" and code.startswith("2")}

    def get_response_map(self, func_name: str) -> typing.Optional[str]:
        """
        Generate response_map for decorator if there are multiple response types.
        Returns a string representation of the response_map dict or None.
        """
        status_codes = self.function_and_status_codes_bundle.get(func_name, {})

        # If there's only one response code, we don't need response_map
        if len(status_codes) <= 1:
            return None

        # Keep 2xx no-content responses (e.g. 204) as None so they don't raise at runtime.
        # A no-content error code is left out, so it still raises instead of returning None.
        no_content_success = self._no_content_success_codes(func_name)
        valid_responses = {
            code: schema for code, schema in status_codes.items() if schema != "None" or code in no_content_success
        }

        # Only no-content codes: the function returns None and needs no response_map
        if len(valid_responses) <= 1 or all(schema == "None" for schema in valid_responses.values()):
            return None

        # Build response_map dict with schemas. prefix
        response_map_parts = []
        if "2XX" in valid_responses:
            success = valid_responses.pop("2XX")
            valid_responses = {**dict.fromkeys(SUCCESS_CODES, success), **valid_responses}
        for status_code, schema_name in sorted(valid_responses.items()):
            # Add schemas. prefix to match the response types
            value = "None" if schema_name == "None" else f"schemas.{schema_name}"
            response_map_parts.append(f"{status_code}: {value}")

        return "{" + ", ".join(response_map_parts) + "}"

    def _read_functions(self, operation: Operation) -> list[Function]:
        """
        The functions of an operation: one, or two if it answers with a stream and with other content.

        This writes all of the schemas that the functions need, apart from the items of the streams.
        """
        func_name, responses, details = operation.func_name, operation.responses, operation.endpoint.operation
        method = operation.endpoint.method.lower()
        for unread in responses.unread:
            console.log(f"[yellow]Warning: {func_name} does not read the stream {utils.terminal_text(unread)}")

        request_body = None
        if method in ["post", "put", "patch"] and details.request_body:
            request_body = utils.follow(details.request_body, self.spec)

        response_types = None
        if responses.others is not None:
            response_types = self.generate_response_types(responses=responses.others, func_name=func_name)
        function_arguments = self.generate_parameters(operation.endpoint.parameters, has_body=request_body is not None)
        # Replace path parameters in URL with sanitized names but DON'T add query args
        # In the clientele api, query args are passed as function parameters, not in the URL
        path_names = {
            name: original
            for name, original in function_arguments.param_name_map.items()
            if name in function_arguments.path_args
        }
        api_url = utils.replace_path_parameters(operation.endpoint.path, path_names)

        content_type = None
        data_class_name = None
        if request_body:
            content_type = self._content_type(request_body)
            data_class_name = self.generate_input_types(request_body, func_name=func_name, content_type=content_type)
        if headers := function_arguments.headers_args:
            header_class_name = self.schemas_generator.generate_headers_class(
                properties=headers,
                func_name=func_name,
            )
        else:
            header_class_name = None

        arguments = {
            "func_name": func_name,
            "function_arguments": function_arguments,
            "data_class_name": data_class_name,
            "header_class_name": header_class_name,
            "api_url": utils.string_literal(api_url),
            "method": method,
            "summary": utils.docstring_text(details.summary or ""),
            "description": utils.docstring_text(details.description or ""),
            "deprecated": details.deprecated,
            "content_type": utils.string_literal(content_type) if content_type else None,
        }
        functions: list[Function] = []
        if response_types is not None:
            response_map = self.get_response_map(func_name)
            functions.append((None, {**arguments, "response_types": response_types, "response_map": response_map}))
        if responses.stream is not None:
            if functions:
                func_name = utils.unique_name(f"{func_name}_stream", self.function_names)
                self.function_names.add(func_name)
            functions.append((responses.stream, {**arguments, "func_name": func_name}))
        return functions

    def _write_function(
        self, stream: typing.Optional[streams.StreamResponse], arguments: dict[str, typing.Any]
    ) -> None:
        if stream is not None:
            item_type = self.item_types.item_type(stream, arguments["func_name"])
            arguments = {
                **arguments,
                "response_types": f"clientele_api.{'AsyncStream' if self.asyncio else 'Stream'}[{item_type}]",
                "streaming_response": stream.streaming_response,
            }
        self.results[arguments["method"]] += 1
        template = writer.templates.get_template(METHOD_TEMPLATE_MAP[arguments["method"]])
        writer.write_to_client(content=template.render(asyncio=self.asyncio, **arguments), output_dir=self.output_dir)
