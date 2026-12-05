"""Check the admission cap and cookie isolation over the real rehearsal HTTPS origin."""

import argparse
import json
from math import ceil
from time import monotonic
from concurrent.futures import ThreadPoolExecutor
from http.cookiejar import CookieJar
import ssl
from urllib.error import HTTPError
from urllib.request import build_opener, HTTPCookieProcessor, HTTPSHandler, ProxyHandler, Request


def visit(opener, origin, method, path="/demo-api/session"):
    payload = b"{}" if method != "GET" else None
    request = Request(
        origin + path,
        method=method,
        data=payload,
        headers={"Origin": origin, "Content-Type": "application/json"},
    )
    started = monotonic()
    try:
        with opener.open(request, timeout=30) as response:
            return response.status, response.read(), monotonic() - started
    except HTTPError as error:
        with error:
            return error.code, b"", monotonic() - started


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("ca")
    parser.add_argument("--admitted", type=int, default=7)
    args = parser.parse_args()
    context = ssl.create_default_context(cafile=args.ca)
    clients = [
        build_opener(
            ProxyHandler({}), HTTPSHandler(context=context), HTTPCookieProcessor(CookieJar())
        )
        for _ in range(9)
    ]
    admissions = []
    try:
        with ThreadPoolExecutor(max_workers=len(clients)) as pool:
            admissions = list(pool.map(lambda client: visit(client, args.origin, "POST"), clients))
            codes = [response[0] for response in admissions]
            assert codes.count(201) == args.admitted, codes
            assert codes.count(429) == len(clients) - args.admitted, codes

            def check(index):
                client = clients[index]
                if codes[index] == 429:
                    assert visit(client, args.origin, "GET", "/api/session")[0] == 401
                    return []
                result = [visit(client, args.origin, "GET", "/api/exceptions")]
                assert result[0][0] == 200 and json.loads(result[0][1]), result[0][0]
                result.append(visit(client, args.origin, "GET", "/customer-api/session"))
                assert result[-1][0] == 200, result[-1][0]
                return [response[2] for response in result]

            latencies = sorted(time for row in pool.map(check, range(len(clients))) for time in row)
        print(
            f"Visitor load: {codes.count(201)} admitted, {codes.count(429)} limited; "
            f"{len(latencies)} authenticated reads, p95 {latencies[ceil(0.95 * len(latencies)) - 1] * 1000:.0f} ms, "
            "no unexpected HTTP outcomes."
        )
    finally:
        for index, result in enumerate(admissions):
            if result[0] == 201:
                visit(clients[index], args.origin, "DELETE")


if __name__ == "__main__":
    main()
