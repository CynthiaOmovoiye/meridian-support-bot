from requests import Response

from src.mcp_client import parse_mcp_response


def make_response(body: str, content_type: str) -> Response:
    response = Response()
    response.status_code = 200
    response._content = body.encode("utf-8")
    response.headers["content-type"] = content_type
    response.encoding = "utf-8"
    return response


def test_parse_json_response():
    response = make_response('{"jsonrpc":"2.0","id":1,"result":{"ok":true}}', "application/json")

    assert parse_mcp_response(response)["result"]["ok"] is True


def test_parse_sse_response():
    response = make_response(
        'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n',
        "text/event-stream",
    )

    assert parse_mcp_response(response)["result"]["ok"] is True

