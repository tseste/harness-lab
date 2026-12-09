# Add backward-compatible catalog pagination

Implement cursor pagination in `catalog.py`. The catalog handler takes a dictionary of query parameters whose values are strings and returns an HTTP status and a JSON-compatible response body.

When the query contains `limit` or `after`, return status 200 and a body with exactly `items` and `next_after`. Items are ordered by increasing integer ID. `after` is an exclusive ID and defaults to 0. `limit` defaults to 2 and can be any integer from 1 to 3. Both parameters accept unsigned base-ten digits. If either parameter is invalid, return status 400 and `{"error": "invalid_pagination"}`.

Apply the existing `in_stock=true` filter before pagination. If matching records remain after the page, set `next_after` to the last returned ID. Otherwise set it to null, including when the page is empty.

Preserve the existing list response when both pagination parameters are absent, including the stock filter and handling of unrelated query parameters. Keep the catalog records as supplied and return independent copies of response records. Use the Python standard library.
