from tools.toolkit_support import schema, prop, result

SCHEMA = schema("image_search", "Search images via DuckDuckGo, with Bing fallback. Returns original image URLs, thumbnails and source pages; download images with download_file.", {
    "query": prop(), "limit": prop("integer", minimum=1, maximum=20), "region": prop(description="Default wt-wt"),
}, ["query"])


def run(args):
    from ddgs import DDGS
    query = str(args["query"]).strip()
    if not query:
        raise ValueError("query is required")
    errors = []
    for backend in ("duckduckgo", "bing"):
        try:
            images = DDGS(timeout=15).images(query, region=args.get("region", "wt-wt"), safesearch="moderate",
                max_results=max(1, min(20, int(args.get("limit", 5)))), backend=backend)
            if images:
                return result({"source": backend, "images": images})
            errors.append(backend + ": no results")
        except Exception as exc:
            errors.append(f"{backend}: {type(exc).__name__}: {str(exc)[:200]}")
    return result({"images": [], "errors": errors})
