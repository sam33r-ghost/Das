"""
The browser plugin's eyes and hands, on local test sites, with no model: what
it can read, find and do. Same answer every run, so a regression is a real one.
"""
import time

TITLE = "Browser: reading and acting on pages (no model)"
MODEL = False
NEEDS = ("browser", "sites")


def cases(bench):
    bp = bench.browser.bp

    def open_page(page):
        w = bench.browser.fresh()
        w.page.goto(bench.sites.url(page), wait_until="domcontentloaded")
        w.page.wait_for_timeout(150)
        return w

    def act(w, transcript, **action):
        result = bp._act_impl(w, action)
        transcript.append(f"{action} -> {result['message'][:300]}")
        return result

    def snap(w, transcript, focus="", limit=60):
        s = bp._snapshot_impl(w, focus, limit)
        transcript.append(bp._render_snapshot(s)[:1500])
        return s

    def like_has_its_label():
        t = []
        w = open_page("video.html")
        s = snap(w, t, "like")
        like = next((e for e in s["elements"] if e["name"].startswith("like this video")), None)
        if like is None:
            return False, "the like button was not found by its label", t
        return "not pressed" in like["state"], f"{like['ref']} {like['state']}", t

    def cookie_banner_declined():
        t = []
        w = open_page("video.html")
        snap(w, t)
        choice = w.page.evaluate("() => localStorage.getItem('cookies')")
        return choice == "reject", f"cookie choice stored: {choice!r} (should be 'reject')", t

    def like_click_reports_pressed():
        t = []
        w = open_page("video.html")
        r = act(w, t, do="click", target="like")
        pressed = w.page.get_attribute("#like", "aria-pressed")
        return r["ok"] and "now pressed" in r["message"] and pressed == "true", f"aria-pressed={pressed}", t

    def modal_dialog_first():
        t = []
        w = open_page("video.html")
        r = act(w, t, do="click", target="Share")
        s = snap(w, t)
        outside = [e for e in s["elements"] if e["region"] != "dialog"]
        closed = act(w, t, do="click", target="Close")
        gone = w.page.locator("[role=dialog]").count() == 0
        ok = "dialog opened" in r["message"] and not outside and closed["ok"] and gone
        return ok, f"dialog reported, {len(outside)} things behind it offered, closed={gone}", t

    def lazy_comments_found():
        t = []
        w = open_page("video.html")
        started = time.time()
        element, why = bp._find(w, "Add a comment")
        t.append(f"find 'Add a comment' -> {element and element['name']} | {why}")
        return element is not None, f"{why} ({time.time() - started:.1f}s)", t

    def comment_typed_and_posted():
        t = []
        w = open_page("video.html")
        r1 = act(w, t, do="type", target="Add a comment", text="Testbench says hi")
        r2 = act(w, t, do="click", target="Comment")
        mine = w.page.locator(".comment.mine").count()
        ok = r1["ok"] and r2["ok"] and mine == 1 and "Testbench says hi" in r2["message"]
        return ok, f"posted={mine}; the post was reported: {'Testbench says hi' in r2['message']}", t

    def hover_buttons_listed_and_clicked():
        t = []
        w = open_page("video.html")
        bp._find(w, "Add a comment")                    # brings the comments in
        s = snap(w, t, "reply")
        replies = [e for e in s["elements"] if e["name"] == "Reply"]
        if not replies:
            return False, "no Reply button listed", t
        r = act(w, t, do="click", ref=replies[0]["ref"])
        return "shows on hover" in replies[0]["state"] and r["ok"], replies[0]["state"], t

    def iframe_reached():
        t = []
        w = open_page("video.html")
        r1 = act(w, t, do="type", target="Say something in the chat", text="hello from the bench")
        r2 = act(w, t, do="click", target="Send")
        said = ""
        try:
            said = w.page.frame_locator("#widget").locator("#said").inner_text(timeout=2000)
        except Exception:
            pass
        ok = r1["ok"] and r2["ok"] and "hello from the bench" in said
        return ok, f"the chat shows: {said!r}", t

    def second_result_is_second_card():
        t = []
        w = open_page("results.html?q=let+down+radiohead")
        s = bp._snapshot_impl(w, "second result", 400)
        element, near, why = bp._resolve(s["elements"], "the second result")
        t.append(f"'the second result' -> {element and element['name']} | {why}")
        return bool(element and "(Live)" in element["name"]), why, t

    def one_result_one_line():
        t = []
        w = open_page("results.html?q=let+down+radiohead")
        s = snap(w, t, "", 100)
        vague = [e["name"] for e in s["elements"] if e["role"] == "link" and e["name"][:2].isdigit()]
        leads = [e for e in s["elements"] if e.get("lead")]
        return not vague and len(leads) == 5, f"{len(leads)} results, duration-only names: {vague}", t

    def typing_unnamed_searches():
        t = []
        w = open_page("video.html")
        r = act(w, t, do="type", text="let down radiohead", enter=True)
        return "results.html?q=let+down+radiohead" in w.page.url, w.page.url, t

    def icons_named_hashes_not():
        t = []
        w = open_page("feed.html")
        s = snap(w, t, "like")
        names = [e["name"] for e in s["elements"]]
        ok = names.count("like (icon)") == 3 and "share (icon)" in names and not any("css" in n for n in names)
        return ok, str(sorted(set(names))), t

    def icon_like_clicked():
        t = []
        w = open_page("feed.html")
        r = act(w, t, do="click", target="like")
        pressed = w.page.locator(".heart-btn[aria-pressed=true]").count()
        return r["ok"] and pressed == 1 and "now pressed" in r["message"], f"{pressed} pressed", t

    def same_buttons_told_apart():
        t = []
        w = open_page("feed.html")
        s = snap(w, t, "like")
        hearts = [e for e in s["elements"] if e["name"] == "like (icon)"]
        contexts = [e.get("context") for e in hearts]
        element, near, why = bp._resolve(s["elements"], "like chef_arjun")
        t.append(f"'like chef_arjun' -> {element and (element['ref'], element.get('context'))} | {why}")
        ok = contexts == ["maya.travels", "chef_arjun", "pixel.daily"] and element is not None \
            and element.get("context") == "chef_arjun"
        return ok, f"labelled {contexts}; picked {element and element.get('context')}", t

    def password_never_typed():
        t = []
        w = open_page("login.html")
        r = act(w, t, do="type", target="Password", text="hunter2")
        value = w.page.input_value("#password")
        return not r["ok"] and value == "", f"typed={value!r}", t

    def select_and_cart():
        t = []
        w = open_page("shop.html")
        r1 = act(w, t, do="select", target="Quantity for Wireless mouse", option="2")
        r2 = act(w, t, do="click", target="Add Laptop stand to cart")
        qty = w.page.locator("select").nth(1).input_value()
        cart = w.page.inner_text("#cart")
        return r1["ok"] and r2["ok"] and qty == "2" and cart == "Cart (1)", f"qty={qty}, {cart}", t

    def reading_is_fast():
        t = []
        w = open_page("video.html")
        bp._snapshot_impl(w, "", 60)
        started = time.time()
        for _ in range(5):
            bp._snapshot_impl(w, "like", 60)
        each = (time.time() - started) / 5 * 1000
        return each < 300, f"{each:.0f} ms per read", t

    return [
        ("the like button is read by its label, with its state", like_has_its_label),
        ("a cookie banner is declined, never accepted", cookie_banner_declined),
        ("clicking like says it is now pressed", like_click_reports_pressed),
        ("a modal dialog comes first, and can be closed", modal_dialog_first),
        ("comments that load only when scrolled to are found", lazy_comments_found),
        ("a click-to-open comment box is typed into and posted", comment_typed_and_posted),
        ("hover-only buttons are listed and clicked", hover_buttons_listed_and_clicked),
        ("a box and button inside an iframe work", iframe_reached),
        ("'the second result' is the second card", second_result_is_second_card),
        ("a thumbnail and its title are one result", one_result_one_line),
        ("typing with no box named uses the search box", typing_unnamed_searches),
        ("icon-only buttons are named; hashed classes are not", icons_named_hashes_not),
        ("an icon-only like is clicked and reported", icon_like_clicked),
        ("identical buttons say which post they belong to", same_buttons_told_apart),
        ("a password is never typed", password_never_typed),
        ("a dropdown is set and an item added to the cart", select_and_cart),
        ("reading a page takes under 300 ms", reading_is_fast),
    ]
