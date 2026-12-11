"""
Automated multi-platform capture layer using Patchright.

Uses per-country Expedia storefronts, browser locales, and timezones from
config.COUNTRIES so each VPN session matches a local user.

Usage:
    python -m expedia_scraper.capture --country IT --headed
    python -m expedia_scraper.capture --country RO --platform expedia --headed
"""
from __future__ import annotations

import argparse
import random
import re
import sys
import tempfile
import time
from pathlib import Path

from . import config, platforms
from .utils import (
    BlockedError,
    assert_egress_country,
    get_logger,
    looks_blocked,
    polite_sleep,
    utc_now_iso,
    write_json,
)

CONSENT_REJECT_SELECTORS = (
    # English
    'button:has-text("Reject all")',
    'button:has-text("Decline all")',
    'button:has-text("Only necessary")',
    'button:has-text("Reject")',
    # Italian / French / German
    'button:has-text("Rifiuta tutto")',
    'button:has-text("Tout refuser")',
    'button:has-text("Alle ablehnen")',
    'button:has-text("Nur notwendige")',
    '#onetrust-reject-all-handler',
    'button[aria-label="Dismiss sign-in info."]',
    'button[aria-label="Dismiss sign in information."]',
)

LOCALIZED_SHOW_MORE_SELECTORS = (
    'button[data-stid="show-more-results"]',
    'button:has-text("Show more")',
    'button:has-text("See more")',
    'button:has-text("Mostra altri")',
    'button:has-text("Mostra di più")',
    'button:has-text("Afficher plus")',
    'button:has-text("Voir plus")',
    'button:has-text("Mehr anzeigen")',
    'button:has-text("Weitere Ergebnisse")',
    'button[data-testid="show-more-button"]',
)


def search_url(plat: platforms.Platform, country: str | None = None) -> str:
    """The fixed itinerary as a URL, routed to the country's Expedia storefront."""
    url = plat.search_url(
        config.CITY,
        config.CHECK_IN,
        config.CHECK_OUT,
        config.ADULTS,
        config.ROOMS,
    )
    if country and plat.key == "expedia":
        c = config.COUNTRIES[country.upper()]
        if url.startswith(plat.base_domain):
            url = c.domain + url[len(plat.base_domain):]
    return url


def _count_cards(page, selectors: tuple[str, ...]) -> tuple[int, str | None]:
    best, which = 0, None
    for sel in selectors:
        try:
            n = page.locator(sel).count()
        except Exception:  # noqa: BLE001
            continue
        if n > best:
            best, which = n, sel
    return best, which


def _dismiss_popups(page, log, extra_selectors: tuple[str, ...] = ()) -> None:
    """Decline non-essential cookies and dismiss login overlays."""
    for sel in (*extra_selectors, *CONSENT_REJECT_SELECTORS):
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible(timeout=1500):
                btn.click(timeout=4000)
                log.info("dismissed overlay/consent via %s", sel)
                page.wait_for_timeout(1000)
        except Exception:  # noqa: BLE001
            continue


def _human_scroll(page, steps: int = 4) -> None:
    """Incremental wheel scrolling to trigger lazy-loaded cards and pagination buttons."""
    for _ in range(steps):
        delta = random.randint(650, 1150)
        page.mouse.wheel(0, delta)
        page.wait_for_timeout(random.randint(250, 550))


def _wait_for_results(page, log, selectors: tuple[str, ...], extra_dismiss: tuple[str, ...]) -> int:
    """Wait for property cards to appear while dismissing any blocking modals."""
    deadline = config.CARD_WAIT_MS
    step = 2000
    waited = 0
    while waited < deadline:
        _dismiss_popups(page, log, extra_dismiss)
        n, sel = _count_cards(page, selectors)
        if n > 0:
            log.info("results rendered after %.1fs: %d cards (%s)", waited / 1000, n, sel)
            return n
        page.wait_for_timeout(step)
        waited += step
    log.warning("no result cards after %.0fs", deadline / 1000)
    return 0


def _advance_results(page, log, selectors: tuple[str, ...], extra_dismiss: tuple[str, ...]) -> bool:
    """Scroll down naturally, dismiss popups, and click 'Show/Load more' if present."""
    _human_scroll(page, steps=random.randint(3, 5))
    _dismiss_popups(page, log, extra_dismiss)

    all_selectors = tuple(dict.fromkeys((*selectors, *LOCALIZED_SHOW_MORE_SELECTORS)))
    for sel in all_selectors:
        try:
            btn = page.locator(sel).first
            if btn.count() and btn.is_visible(timeout=1500):
                btn.scroll_into_view_if_needed(timeout=5000)
                page.wait_for_timeout(random.randint(300, 700))
                btn.click(timeout=10_000)
                log.info("clicked show-more (%s)", sel)
                return True
        except Exception:  # noqa: BLE001
            continue

    try:
        page.mouse.wheel(0, random.randint(1800, 2800))
        return True
    except Exception:  # noqa: BLE001
        return False


def _launch_patchright_context(
    pw,
    tmp_profile: str,
    headless: bool,
    channel: str | None,
    log,
    locale: str,
    timezone_id: str,
):
    """Launch Patchright persistent context with country-matched locale & timezone."""
    base_kwargs: dict = {
        "user_data_dir": tmp_profile,
        "headless": headless,
        "locale": locale,
        "timezone_id": timezone_id,
        "no_viewport": True,
    }
    if channel:
        try:
            return pw.chromium.launch_persistent_context(channel=channel, **base_kwargs)
        except Exception as exc:  # noqa: BLE001
            log.warning("channel=%r unavailable (%s); falling back to bundled Chromium", channel, exc)
    return pw.chromium.launch_persistent_context(**base_kwargs)


def capture_single(
    country: str,
    plat: platforms.Platform,
    max_properties: int,
    headless: bool,
    egress: dict,
    channel: str | None = "chrome",
) -> Path:
    try:
        from patchright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover
        raise SystemExit(
            "Patchright is not installed. Run:\n"
            "  pip install -r requirements.txt\n"
            "  patchright install chrome"
        ) from exc

    c = config.COUNTRIES[country]
    stamp = utc_now_iso().replace(":", "").replace("-", "")
    outdir = config.RAW / f"{plat.key}_{country}_{stamp}"
    (outdir / "api").mkdir(parents=True, exist_ok=True)
    log = get_logger(
        f"capture.{plat.key}.{country}",
        config.LOGS / f"capture_{plat.key}_{country}_{stamp}.log",
    )

    url = search_url(plat, country)
    log.info("[%s | %s] locale=%s tz=%s target: %s", plat.name, country, c.locale, c.timezone, url)

    url_patterns = getattr(plat, "api_url_patterns", ()) or config.CAPTURE_URL_PATTERNS
    dismiss_sels = getattr(plat, "dismiss_selectors", ())

    meta = {
        "country_code": country,
        "country_name": c.name,
        "country_id": c.country_id,
        "richer_country": c.richer,
        "platform": plat.name,
        "platform_key": plat.key,
        "engine": "patchright",
        "extraction_time": utc_now_iso(),
        "egress": egress,
        "requested_url": url,
        "storefront_domain": c.domain,
        "locale": c.locale,
        "timezone": c.timezone,
        "accept_language": c.accept_language,
        "check_in": config.CHECK_IN,
        "check_out": config.CHECK_OUT,
        "adults": config.ADULTS,
        "rooms": config.ROOMS,
        "api_responses": [],
    }

    saved = {"n": 0}

    with tempfile.TemporaryDirectory(prefix=f"pr_{plat.key}_{country}_") as tmp_profile:
        with sync_playwright() as pw:
            ctx = _launch_patchright_context(
                pw, tmp_profile, headless, channel, log,
                locale=c.locale, timezone_id=c.timezone,
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.set_default_timeout(config.PAGE_TIMEOUT_MS)

            meta["user_agent"] = page.evaluate("() => navigator.userAgent")

            def on_response(resp):
                try:
                    if not any(p in resp.url for p in url_patterns):
                        return
                    ctype = (resp.headers or {}).get("content-type", "")
                    if "json" not in ctype:
                        return
                    body = resp.text()
                    if len(body) < 200:
                        return
                    saved["n"] += 1
                    fname = f"{saved['n']:04d}_{re.sub(r'[^a-zA-Z0-9]+', '_', resp.url)[:80]}.json"
                    (outdir / "api" / fname).write_text(body, encoding="utf-8")
                    meta["api_responses"].append(
                        {
                            "file": f"api/{fname}",
                            "url": resp.url,
                            "status": resp.status,
                            "bytes": len(body),
                        }
                    )
                except Exception:  # noqa: BLE001
                    pass

            page.on("response", on_response)

            resp = page.goto(url, wait_until="domcontentloaded")
            meta["http_status"] = resp.status if resp else None
            page.wait_for_timeout(3000)

            # Re-navigate if a bot-challenge reload stripped regionId
            if "challengeReferer" in page.url and "regionId=" not in page.url:
                log.info("challenge reload stripped regionId (%s); re-navigating to target URL", page.url)
                page.goto(url, wait_until="domcontentloaded")
                page.wait_for_timeout(3000)

            n_cards = _wait_for_results(page, log, plat.card_selectors, dismiss_sels)

            visible = ""
            try:
                visible = page.inner_text("body")[:20_000]
            except Exception:  # noqa: BLE001
                pass
            sig = looks_blocked(visible)
            meta["visible_text_sample"] = visible[:2000]

            if n_cards > 0:
                if sig:
                    log.warning(
                        "saw %r in page text, but %d result cards rendered - continuing",
                        sig,
                        n_cards,
                    )
            else:
                (outdir / "blocked.html").write_text(page.content(), encoding="utf-8")
                try:
                    page.screenshot(path=str(outdir / "blocked.png"), full_page=False)
                except Exception:  # noqa: BLE001
                    pass
                meta["blocked_signal"] = sig
                meta["final_url"] = page.url
                write_json(outdir / "metadata.json", meta)
                ctx.close()
                if sig:
                    raise BlockedError(
                        f"{plat.name} served a challenge page ({sig!r}) for {country}. "
                        f"Evidence saved in {outdir.name}."
                    )
                raise BlockedError(
                    f"No result cards rendered on {plat.name} for {country} after "
                    f"{config.CARD_WAIT_MS // 1000}s. Check {outdir.name}/blocked.png."
                )

            stalls = 0
            for _ in range(config.MAX_SHOW_MORE_CLICKS):
                n, sel = _count_cards(page, plat.card_selectors)
                log.info("loaded %d property cards (selector=%s)", n, sel)
                if n >= max_properties:
                    break
                before = n
                if not _advance_results(page, log, plat.show_more_selectors, dismiss_sels):
                    log.info("no way to load more results; stopping")
                    break
                polite_sleep()
                after, _ = _count_cards(page, plat.card_selectors)
                if after <= before:
                    stalls += 1
                    if stalls >= 3:
                        log.info("result count stopped growing at %d; stopping", after)
                        break
                else:
                    stalls = 0

            n_final, sel_final = _count_cards(page, plat.card_selectors)
            meta["cards_loaded"] = n_final
            meta["card_selector_used"] = sel_final
            meta["final_url"] = page.url
            meta["final_title"] = page.title()
            meta["extraction_time_end"] = utc_now_iso()

            (outdir / "page.html").write_text(page.content(), encoding="utf-8")
            try:
                page.screenshot(path=str(outdir / "page.png"), full_page=False)
            except Exception:  # noqa: BLE001
                pass
            write_json(outdir / "metadata.json", meta)

            ctx.close()

    log.info("saved %d cards and %d API payloads to %s", n_final, saved["n"], outdir)
    if meta["final_url"] != url:
        log.warning("%s redirected to %s - recorded in metadata", plat.name, meta["final_url"])
    return outdir


def capture(
    country: str,
    max_properties: int,
    headless: bool,
    allow_vpn_override: bool,
    platform_key: str | None = None,
    channel: str | None = "chrome",
) -> list[Path]:
    country = country.upper()
    if country not in config.COUNTRIES:
        raise SystemExit(f"--country must be one of {sorted(config.COUNTRIES)}")

    egress = assert_egress_country(country, allow_override=allow_vpn_override)

    if (platform_key or "").lower() == "all":
        targets = list(platforms.PLATFORMS.values())
    else:
        targets = [platforms.get(platform_key)]

    outputs: list[Path] = []
    for idx, plat in enumerate(targets):
        last_err: Exception | None = None
        for attempt in range(1, config.MAX_RETRIES + 1):
            try:
                out = capture_single(
                    country=country,
                    plat=plat,
                    max_properties=max_properties,
                    headless=headless,
                    egress=egress,
                    channel=channel,
                )
                outputs.append(out)
                last_err = None
                break
            except BlockedError as exc:
                last_err = exc
                if attempt < config.MAX_RETRIES:
                    wait_s = random.uniform(15.0, 30.0)
                    print(
                        f"[{plat.name}] Attempt {attempt}/{config.MAX_RETRIES} blocked/empty. "
                        f"Cooling down {wait_s:.1f}s before retry...",
                        file=sys.stderr,
                    )
                    time.sleep(wait_s)
        if last_err is not None:
            raise last_err

        if idx < len(targets) - 1:
            polite_sleep(8.0, 15.0)

    return outputs


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Automated multi-platform capture via Patchright.")
    ap.add_argument("--country", required=True, help="IT FR DE HU RO BG")
    ap.add_argument(
        "--platform",
        default=platforms.DEFAULT,
        help=f"one of {sorted(platforms.PLATFORMS)} or 'all' (default: {platforms.DEFAULT})",
    )
    ap.add_argument("--max-properties", type=int, default=config.CAPTURE_PROPERTIES)
    ap.add_argument("--headed", action="store_true", help="show the browser window (recommended for stealth)")
    ap.add_argument(
        "--channel",
        default="chrome",
        help="browser channel (default: 'chrome', falls back to bundled Chromium if missing)",
    )
    ap.add_argument(
        "--i-know-the-vpn-is-wrong",
        action="store_true",
        help="skip the hard VPN check (only for offline testing)",
    )
    a = ap.parse_args(argv)
    try:
        outs = capture(
            a.country,
            a.max_properties,
            headless=not a.headed,
            allow_vpn_override=a.i_know_the_vpn_is_wrong,
            platform_key=a.platform,
            channel=a.channel,
        )
    except BlockedError as exc:
        print(f"\nBLOCKED: {exc}\n", file=sys.stderr)
        return 2
    for out in outs:
        print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())