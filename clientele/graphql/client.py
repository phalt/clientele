# clientele/graphql/client.py
from __future__ import annotations

import functools
import inspect
import typing

from clientele.api import APIClient, request_context
from clientele.api.client import public_signature

_P = typing.ParamSpec("_P")
_R = typing.TypeVar("_R")


class GraphQLClient(APIClient):
    """
    Specialized client for GraphQL APIs.
    """

    def query(
        self,
        query_string: str,
        *,
        response_map: dict[int, type[typing.Any]] | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        """
        Decorator for GraphQL queries.

        Args:
            query_string: GraphQL query with variable placeholders
            response_map: Optional mapping of HTTP status codes to response models

        Example:
            ```python
            @client.query('''
                query($owner: String!, $name: String!) {
                    repository(owner: $owner, name: $name) {
                        name
                        stargazerCount
                    }
                }
            ''')
            def get_repo(result: RepositoryData, owner: str, name: str) -> Repository:
                return result.repository
            ```
        """
        return self._create_graphql_decorator("POST", query_string, response_map=response_map)  # type: ignore[return-value]

    def mutation(
        self,
        mutation_string: str,
        *,
        response_map: dict[int, type[typing.Any]] | None = None,
    ) -> typing.Callable[[typing.Callable[typing.Concatenate[typing.Any, _P], _R]], typing.Callable[_P, _R]]:
        """
        Decorator for GraphQL mutations.

        Args:
            mutation_string: GraphQL mutation with variable placeholders
            response_map: Optional mapping of HTTP status codes to response models

        Example:
            ```python
            @client.mutation('''
                mutation($title: String!) {
                    createIssue(input: {title: $title}) {
                        issue { id title }
                    }
                }
            ''')
            def create_issue(result: IssueData, title: str) -> Issue:
                return result.createIssue.issue
            ```
        """
        return self._create_graphql_decorator("POST", mutation_string, response_map=response_map)  # type: ignore[return-value]

    def _create_graphql_decorator(
        self,
        method: str,
        graphql_string: str,
        *,
        response_map: dict[int, type[typing.Any]] | None = None,
    ) -> typing.Callable[[typing.Any], typing.Any]:
        """
        Create a GraphQL decorator using Clientele's existing decorator machinery.
        """

        def decorator(func: typing.Any) -> typing.Any:
            context = request_context.build_request_context(
                method=method,
                path="",  # GraphQL uses a single endpoint
                func=func,
                response_map=response_map,
            )

            if inspect.iscoroutinefunction(func):

                @functools.wraps(func)
                async def async_wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                    return await self._execute_graphql_async(context, graphql_string, args, kwargs)

                setattr(async_wrapper, "__signature__", public_signature(context.signature))
                return async_wrapper

            @functools.wraps(func)
            def wrapper(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
                return self._execute_graphql_sync(context, graphql_string, args, kwargs)

            setattr(wrapper, "__signature__", public_signature(context.signature))
            return wrapper

        return decorator

    def _execute_graphql_sync(
        self,
        context: request_context.RequestContext,
        graphql_string: str,
        args: tuple[typing.Any, ...],
        kwargs: dict[str, typing.Any],
    ) -> typing.Any:
        """Execute a synchronous GraphQL request."""
        bound, headers = self._bind_arguments(context, args, kwargs)

        payload = {
            "query": graphql_string,
            "variables": self._extract_variables(bound),
        }

        response = self._send_request(
            method=context.method,
            url=context.path_template,
            query_params=None,
            data_payload=payload,
            headers_override=headers,
            response_map=context.response_map,
        )

        parsed_result = self._parse_response(
            response=response,
            annotation=context.type_hints.get("result", inspect._empty),
            response_map=context.response_map,
        )

        call_args = dict(bound.arguments)

        if "result" in context.signature.parameters:
            call_args["result"] = parsed_result
        if "response" in context.signature.parameters:
            call_args["response"] = response

        return context.func(**call_args)

    async def _execute_graphql_async(
        self,
        context: request_context.RequestContext,
        graphql_string: str,
        args: tuple[typing.Any, ...],
        kwargs: dict[str, typing.Any],
    ) -> typing.Any:
        """Execute an asynchronous GraphQL request."""
        bound, headers = self._bind_arguments(context, args, kwargs)

        payload = {
            "query": graphql_string,
            "variables": self._extract_variables(bound),
        }

        response = await self._send_request_async(
            method=context.method,
            url=context.path_template,
            query_params=None,
            data_payload=payload,
            headers_override=headers,
            response_map=context.response_map,
        )

        parsed_result = self._parse_response(
            response=response,
            annotation=context.type_hints.get("result", inspect._empty),
            response_map=context.response_map,
        )

        call_args = dict(bound.arguments)

        if "result" in context.signature.parameters:
            call_args["result"] = parsed_result
        if "response" in context.signature.parameters:
            call_args["response"] = response

        return await context.func(**call_args)

    @staticmethod
    def _bind_arguments(
        context: request_context.RequestContext, args: tuple[typing.Any, ...], kwargs: dict[str, typing.Any]
    ) -> tuple[inspect.BoundArguments, dict[str, str] | None]:
        """
        Match the caller's arguments to the function's parameters.

        Returns them with the `headers` for this request, unless the function has its own `headers` parameter.
        """
        headers = None
        if "headers" not in context.signature.parameters:
            kwargs = dict(kwargs)
            headers = kwargs.pop("headers", None)
        bound = public_signature(context.signature).bind_partial(*args, **kwargs)
        bound.apply_defaults()
        return bound, headers

    def _extract_variables(self, bound: inspect.BoundArguments) -> dict[str, typing.Any]:
        """
        Extract GraphQL variables from function arguments.

        Filters out None values to follow GraphQL best practices.
        """
        variables = {name: value for name, value in bound.arguments.items() if name != "self" and value is not None}
        return self._prepare_data_payload(variables)
