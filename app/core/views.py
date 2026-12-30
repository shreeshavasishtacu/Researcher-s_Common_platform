import json
import os
import re
from functools import lru_cache
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .db import execute, fetch_all, fetch_one, log_event
from .forms import PostForm, ProfileForm, RegisterForm, department_choices
from .models import User


def parse_tags(text):
    seen, out = set(), []
    for t in (text or "").split(","):
        t = " ".join(t.lower().split())
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out[:10]


def home(request):
    counts = fetch_one(
        "SELECT (SELECT COUNT(*) FROM papers) AS papers, "
        "(SELECT COUNT(*) FROM users) AS accounts, "
        "(SELECT COUNT(*) FROM posts) AS posts, "
        "(SELECT COUNT(*) FROM saves) AS saves")
    return render(request, "core/home.html", counts)


def register(request):
    if request.user.is_authenticated:
        return redirect("home")
    form = RegisterForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        user = User.objects.create_user(
            username=d["username"], email=d["email"], password=d["password"],
            role=d["role"], full_name=d["full_name"],
            interests_text=d["interests_text"],
            department_id=int(d["department"]))
        execute("UPDATE users SET interest_tags = %s WHERE id = %s",
                [parse_tags(d["interest_tags"]), user.id])
        login(request, user)
        return redirect("home")
    return render(request, "core/register.html", {"form": form})


def members(request):
    q = request.GET.get("q", "").strip()
    dept = request.GET.get("dept", "").strip()
    like = f"%{q}%"
    rows = fetch_all(
        """SELECT u.username, u.full_name, u.role, u.interest_tags,
                  d.name AS department,
                  (SELECT COUNT(*) FROM follows_user f
                    WHERE f.followee_id = u.id) AS followers
           FROM users u LEFT JOIN departments d ON d.id = u.department_id
           WHERE (%s = '' OR u.full_name ILIKE %s OR u.username ILIKE %s
                  OR u.interests_text ILIKE %s
                  OR array_to_string(u.interest_tags, ' ') ILIKE %s)
            AND (%s = '' OR d.id::text = %s)
            AND u.role <> 'admin'
             AND NOT EXISTS (SELECT 1 FROM account_flags f WHERE f.user_id = u.id)
           ORDER BY followers DESC, u.full_name
           LIMIT 100""",
        [q, like, like, like, like, dept, dept])
    return render(request, "core/members.html", {
        "members": rows, "q": q, "dept": dept,
        "departments": department_choices()})


def member_detail(request, username):
    profile = fetch_one(
        """SELECT u.id, u.username, u.full_name, u.role, u.interests_text,
                  u.interest_tags, u.links, u.created_at, d.name AS department
           FROM users u LEFT JOIN departments d ON d.id = u.department_id
           WHERE u.username = %s""", [username])
    if profile is None:
        raise Http404("No such member")
    if profile["role"] == "admin" and getattr(request.user, "role", "") != "admin":
        raise Http404("No such member")
    uid = profile["id"]
    counts = fetch_one(
        """SELECT
             (SELECT COUNT(*) FROM follows_user WHERE followee_id = %s) AS followers,
             (SELECT COUNT(*) FROM follows_user WHERE follower_id = %s) AS following,
             (SELECT COUNT(*) FROM saves WHERE user_id = %s) AS saved,
             (SELECT COUNT(*) FROM posts
               WHERE author_id = %s AND parent_id IS NULL) AS posts""",
        [uid, uid, uid, uid])
    topics = [r["topic"] for r in fetch_all(
        "SELECT topic FROM follows_topic WHERE user_id = %s ORDER BY topic", [uid])]
    posts = fetch_all(
        """SELECT id, title, body, tags, created_at FROM posts
           WHERE author_id = %s AND parent_id IS NULL
           ORDER BY created_at DESC LIMIT 10""", [uid])
    is_me = request.user.is_authenticated and request.user.id == uid
    is_following = False
    if request.user.is_authenticated and not is_me:
        is_following = fetch_one(
            "SELECT 1 AS x FROM follows_user WHERE follower_id = %s AND followee_id = %s",
            [request.user.id, uid]) is not None
    return render(request, "core/member_detail.html", {
        "profile": profile, "counts": counts, "topics": topics, "posts": posts,
        "is_me": is_me, "is_following": is_following})


@login_required
def profile_edit(request):
    me = fetch_one(
        "SELECT full_name, department_id, interests_text, interest_tags, links "
        "FROM users WHERE id = %s", [request.user.id])
    initial = {
        "full_name": me["full_name"] or "",
        "department": str(me["department_id"] or ""),
        "interests_text": me["interests_text"] or "",
        "interest_tags": ", ".join(me["interest_tags"] or []),
        "links": "\n".join(me["links"] or []),
    }
    form = ProfileForm(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        execute(
            "UPDATE users SET full_name = %s, department_id = %s, "
            "interests_text = %s, interest_tags = %s, links = %s WHERE id = %s",
            [d["full_name"], int(d["department"]), d["interests_text"],
             parse_tags(d["interest_tags"]), d["links"], request.user.id])
        messages.success(request, "Profile updated.")
        return redirect("member_detail", username=request.user.username)
    return render(request, "core/profile_edit.html", {"form": form})


@login_required
@require_POST
def follow_user(request, username):
    target = fetch_one("SELECT id FROM users WHERE username = %s", [username])
    if target is None:
        raise Http404("No such member")
    if target["id"] != request.user.id:
        removed = execute(
            "DELETE FROM follows_user WHERE follower_id = %s AND followee_id = %s",
            [request.user.id, target["id"]])
        if removed == 0:
            execute(
                "INSERT INTO follows_user (follower_id, followee_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING", [request.user.id, target["id"]])
    return redirect("member_detail", username=username)


@login_required
@require_POST
def follow_topic(request):
    topic = " ".join(request.POST.get("topic", "").lower().split())[:60]
    if topic:
        execute("INSERT INTO follows_topic (user_id, topic) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING", [request.user.id, topic])
    return redirect("member_detail", username=request.user.username)


@login_required
@require_POST
def unfollow_topic(request):
    topic = " ".join(request.POST.get("topic", "").lower().split())[:60]
    execute("DELETE FROM follows_topic WHERE user_id = %s AND topic = %s",
            [request.user.id, topic])
    return redirect("member_detail", username=request.user.username)

# ---------------------------------------------------------------- posts (F2)

PAGE_SIZE = 20

POST_COLS = """p.id, p.title, p.body, p.tags, p.created_at, p.attached_paper_id,
    u.username, u.full_name, pa.title AS paper_title,
    (SELECT COUNT(*) FROM upvotes v WHERE v.post_id = p.id) AS votes"""

FEED_WHERE = """(
    p.author_id IN (SELECT followee_id FROM follows_user WHERE follower_id = %s)
    OR p.tags && COALESCE((SELECT array_agg(topic) FROM follows_topic
                           WHERE user_id = %s), '{}'::text[])
    OR p.author_id = %s)"""

THREAD_SQL = """
WITH RECURSIVE thread AS (
    SELECT id, parent_id, author_id, body, created_at
    FROM posts WHERE parent_id = %s
  UNION ALL
    SELECT p.id, p.parent_id, p.author_id, p.body, p.created_at
    FROM posts p JOIN thread t ON p.parent_id = t.id
)
SELECT t.id, t.parent_id, t.body, t.created_at, u.username, u.full_name,
       (SELECT COUNT(*) FROM upvotes v WHERE v.post_id = t.id) AS votes,
       EXISTS (SELECT 1 FROM upvotes v
               WHERE v.post_id = t.id AND v.user_id = %s) AS voted
FROM thread t JOIN users u ON u.id = t.author_id
ORDER BY t.created_at
"""

THREAD_IDS_SQL = """
WITH RECURSIVE thread AS (
    SELECT id FROM posts WHERE parent_id = %s
  UNION ALL
    SELECT p.id FROM posts p JOIN thread t ON p.parent_id = t.id
)
SELECT id FROM thread
"""


def _page(request):
    try:
        return max(1, int(request.GET.get("page", 1)))
    except ValueError:
        return 1


def comment_counts(post_ids):
    if not post_ids:
        return {}
    rows = fetch_all(
        """WITH RECURSIVE t AS (
               SELECT id AS root, id FROM posts WHERE id = ANY(%s)
             UNION ALL
               SELECT t.root, p.id FROM posts p JOIN t ON p.parent_id = t.id)
           SELECT root, COUNT(*) - 1 AS n FROM t GROUP BY root""", [post_ids])
    return {r["root"]: r["n"] for r in rows}


def list_posts(where, params, page):
    rows = fetch_all(
        f"""SELECT {POST_COLS}
            FROM posts p JOIN users u ON u.id = p.author_id
            LEFT JOIN papers pa ON pa.id = p.attached_paper_id
            WHERE p.parent_id IS NULL AND {where}
                AND p.author_id NOT IN (SELECT user_id FROM account_flags)
            ORDER BY p.created_at DESC LIMIT %s OFFSET %s""",
        params + [PAGE_SIZE + 1, (page - 1) * PAGE_SIZE])
    has_next = len(rows) > PAGE_SIZE
    rows = rows[:PAGE_SIZE]
    counts = comment_counts([r["id"] for r in rows])
    for r in rows:
        r["comments"] = counts.get(r["id"], 0)
    return rows, has_next


def _list_context(rows, has_next, page, heading, tag="", fallback=False):
    return {"posts": rows, "has_next": has_next, "page": page,
            "prev": page - 1, "nxt": page + 1, "heading": heading,
            "tag": tag, "fallback": fallback}


def posts_all(request):
    tag = request.GET.get("tag", "").strip().lower()[:60]
    page = _page(request)
    if tag:
        rows, has_next = list_posts("%s = ANY(p.tags)", [tag], page)
        heading = f"Posts tagged {tag}"
    else:
        rows, has_next = list_posts("TRUE", [], page)
        heading = "All posts"
    return render(request, "core/posts_list.html",
                  _list_context(rows, has_next, page, heading, tag))


@login_required
def feed(request):
    uid = request.user.id
    page = _page(request)
    rows, has_next = list_posts(FEED_WHERE, [uid, uid, uid], page)
    fallback = False
    if not rows and page == 1:
        rows, has_next = list_posts("TRUE", [], 1)
        fallback = True
    return render(request, "core/posts_list.html",
                  _list_context(rows, has_next, page, "Your feed",
                                fallback=fallback))


@login_required
def post_new(request):
    choices = [(str(r["id"]), r["title"][:90]) for r in fetch_all(
        "SELECT p.id, p.title FROM saves s JOIN papers p ON p.id = s.paper_id "
        "WHERE s.user_id = %s ORDER BY s.saved_at DESC", [request.user.id])]
    pre = request.GET.get("paper", "")
    if pre.isdigit() and len(pre) < 10 and pre not in {c[0] for c in choices}:
        extra = fetch_one("SELECT id, title FROM papers WHERE id = %s", [int(pre)])
        if extra:
            choices.insert(0, (str(extra["id"]), extra["title"][:90]))
    form = PostForm(request.POST or None, paper_choices=choices,
                    initial={"paper": pre})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        paper_id = int(d["paper"]) if d["paper"] else None
        row = fetch_all(
            "INSERT INTO posts (author_id, title, body, tags, attached_paper_id) "
            "VALUES (%s, %s, %s, %s, %s) RETURNING id",
            [request.user.id, d["title"], d["body"], parse_tags(d["tags"]),
             paper_id])[0]
        log_event(request.user.id, "post", paper_id)
        messages.success(request, "Post published.")
        return redirect("post_detail", post_id=row["id"])
    return render(request, "core/post_new.html", {"form": form})


def build_thread(rows, root_id):
    children = {}
    for r in rows:
        children.setdefault(r["parent_id"], []).append(r)
    out = []
    stack = [(c, 0) for c in reversed(children.get(root_id, []))]
    while stack:
        row, depth = stack.pop()
        row["level"] = min(depth, 5)
        out.append(row)
        for child in reversed(children.get(row["id"], [])):
            stack.append((child, depth + 1))
    return out


def post_detail(request, post_id):
    uid = request.user.id if request.user.is_authenticated else 0
    post = fetch_one(
        """SELECT p.id, p.title, p.body, p.tags, p.created_at, p.attached_paper_id,
                  u.username, u.full_name, pa.title AS paper_title,
                  (SELECT COUNT(*) FROM upvotes v WHERE v.post_id = p.id) AS votes,
                  EXISTS (SELECT 1 FROM upvotes v
                          WHERE v.post_id = p.id AND v.user_id = %s) AS voted
           FROM posts p JOIN users u ON u.id = p.author_id
           LEFT JOIN papers pa ON pa.id = p.attached_paper_id
           WHERE p.id = %s AND p.parent_id IS NULL""", [uid, post_id])
    if post is None:
        raise Http404("No such post")
    thread = build_thread(fetch_all(THREAD_SQL, [post_id, uid]), post_id)
    return render(request, "core/post_detail.html",
                  {"post": post, "thread": thread})


@login_required
@require_POST
def add_comment(request, post_id):
    root = fetch_one(
        "SELECT id FROM posts WHERE id = %s AND parent_id IS NULL", [post_id])
    if root is None:
        raise Http404("No such post")
    body = request.POST.get("body", "").strip()[:2000]
    if not body:
        messages.error(request, "A comment cannot be empty.")
        return redirect("post_detail", post_id=post_id)
    parent = post_id
    raw = request.POST.get("parent", "")
    if raw.isdigit() and len(raw) < 10:
        ids = {r["id"] for r in fetch_all(THREAD_IDS_SQL, [post_id])}
        if int(raw) in ids:
            parent = int(raw)
    row = fetch_all(
        "INSERT INTO posts (author_id, parent_id, body) VALUES (%s, %s, %s) "
        "RETURNING id", [request.user.id, parent, body])[0]
    log_event(request.user.id, "comment")
    return redirect(f"{reverse('post_detail', args=[post_id])}#c{row['id']}")


@login_required
@require_POST
def toggle_upvote(request, post_id):
    target = fetch_one("SELECT id, author_id FROM posts WHERE id = %s", [post_id])
    if target is None:
        raise Http404("No such post")
    if target["author_id"] != request.user.id:
        removed = execute(
            "DELETE FROM upvotes WHERE user_id = %s AND post_id = %s",
            [request.user.id, post_id])
        if removed == 0:
            execute("INSERT INTO upvotes (user_id, post_id) VALUES (%s, %s) "
                    "ON CONFLICT DO NOTHING", [request.user.id, post_id])
            log_event(request.user.id, "upvote")
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(
            nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect("posts_all")

# ---------------------------------------------------------------- library (F3)

@lru_cache(maxsize=1)
def _openalex_pdf_index():
    """Read open-access PDF URLs from existing raw OpenAlex JSON in MinIO, if reachable."""
    idx = {}
    try:
        from minio import Minio
        user = os.environ.get("MINIO_ROOT_USER")
        pwd = os.environ.get("MINIO_ROOT_PASSWORD")
        if not user or not pwd:
            return idx
        endpoint = os.environ.get("MINIO_ENDPOINT", "localhost:9000")
        mc = Minio(endpoint, access_key=user, secret_key=pwd, secure=False)
        for obj in mc.list_objects("raw", prefix="openalex/", recursive=True):
            resp = mc.get_object("raw", obj.object_name)
            try:
                data = json.loads(resp.read())
            finally:
                resp.close()
                resp.release_conn()
            for w in data.get("results") or []:
                loc = w.get("primary_location") or {}
                pdf_url = loc.get("pdf_url") or ""
                if loc.get("is_oa") and pdf_url.startswith(("http://", "https://")):
                    idx[w["id"]] = pdf_url
    except Exception:
        return {}
    return idx


def _attach_paper_access(paper, source_rows=None, author_limit=5):
    """Enrich a paper dict with honest source/OpenAlex/open-access PDF metadata."""
    sources = []
    openalex_id = paper.get("openalex_id") or ""
    if source_rows is not None:
        seen = set()
        for r in source_rows:
            src = r.get("source")
            if src and src not in seen:
                seen.add(src)
                sources.append(src)
            if src == "openalex" and not openalex_id and r.get("source_id"):
                openalex_id = r["source_id"]
        sources.sort()
        paper["sources"] = sources
    url = (paper.get("url") or "").strip()
    doi = (paper.get("doi") or "").strip()
    doi_url = f"https://doi.org/{doi}" if doi else ""
    source_url = url if url.startswith(("http://", "https://")) else doi_url
    pdf_url = ""
    if url.startswith(("http://", "https://")) and url.lower().split("?")[0].endswith(".pdf"):
        pdf_url = url
    elif openalex_id:
        pdf_url = _openalex_pdf_index().get(openalex_id, "")
    paper["openalex_id"] = openalex_id
    paper["openalex_short"] = openalex_id.rsplit("/", 1)[-1] if openalex_id else ""
    paper["openalex_url"] = openalex_id if openalex_id.startswith(("http://", "https://")) else ""
    paper["doi_url"] = doi_url
    paper["source_url"] = source_url
    paper["pdf_url"] = pdf_url
    paper["more_authors"] = len(paper.get("authors") or []) > author_limit
    return paper


def _cluster_sources_map(canonical_ids):
    if not canonical_ids:
        return {}
    rows = fetch_all(
        """SELECT c.canonical_id, ps.source, ps.source_id
           FROM paper_clusters c
           JOIN paper_sources ps ON ps.paper_id = c.paper_id
           WHERE c.canonical_id = ANY(%s)""", [canonical_ids])
    by_cid = {}
    for r in rows:
        by_cid.setdefault(r["canonical_id"], []).append(r)
    return by_cid


def canonical_id(paper_id):
    row = fetch_one("SELECT canonical_id FROM paper_clusters WHERE paper_id = %s",
                    [paper_id])
    return row["canonical_id"] if row else paper_id


def clean_collection(text):
    c = " ".join((text or "").split())[:60]
    return c or "Unsorted"


def paper_detail(request, paper_id):
    cid = canonical_id(paper_id)
    if cid != paper_id:
        return redirect("paper_detail", paper_id=cid)
    paper = fetch_one(
        "SELECT id, title, abstract, authors, year, doi, venue, url, topics "
        "FROM papers WHERE id = %s", [cid])
    if paper is None:
        raise Http404("No such paper")
    saves = fetch_one(
        """SELECT COUNT(DISTINCT s.user_id) AS n
           FROM saves s JOIN paper_clusters c ON c.paper_id = s.paper_id
           WHERE c.canonical_id = %s""", [cid])["n"]
    source_rows = fetch_all(
        """SELECT ps.source, ps.source_id FROM paper_sources ps
           JOIN paper_clusters c ON c.paper_id = ps.paper_id
           WHERE c.canonical_id = %s""", [cid])
    _attach_paper_access(paper, source_rows, author_limit=8)
    sources = paper.get("sources") or []
    posts = fetch_all(
        """SELECT p.id, p.title, p.created_at, u.username, u.full_name
           FROM posts p JOIN users u ON u.id = p.author_id
           WHERE p.parent_id IS NULL AND p.attached_paper_id IN
                 (SELECT paper_id FROM paper_clusters WHERE canonical_id = %s)
           ORDER BY p.created_at DESC LIMIT 5""", [cid])
    my_save, my_collections = None, []
    if request.user.is_authenticated:
        log_event(request.user.id, "view", cid)
        my_save = fetch_one(
            "SELECT collection, note FROM saves WHERE user_id = %s AND paper_id = %s",
            [request.user.id, cid])
        my_collections = [r["collection"] for r in fetch_all(
            "SELECT DISTINCT collection FROM saves WHERE user_id = %s "
            "ORDER BY collection", [request.user.id])]
    show_pdf = bool(paper["pdf_url"] and request.GET.get("view") == "pdf")
    return render(request, "core/paper_detail.html", {
        "paper": paper, "saves": saves, "sources": sources, "posts": posts,
        "my_save": my_save, "my_collections": my_collections,
        "more_authors": paper["more_authors"], "show_pdf": show_pdf})


@login_required
@require_POST
def paper_save(request, paper_id):
    cid = canonical_id(paper_id)
    if fetch_one("SELECT 1 AS x FROM papers WHERE id = %s", [cid]) is None:
        raise Http404("No such paper")
    if request.POST.get("action") == "remove":
        execute("DELETE FROM saves WHERE user_id = %s AND paper_id = %s",
                [request.user.id, cid])
        messages.success(request, "Removed from your library.")
    else:
        collection = clean_collection(request.POST.get("collection"))
        note = request.POST.get("note", "").strip()[:2000] or None
        existing = fetch_one(
            "SELECT 1 AS x FROM saves WHERE user_id = %s AND paper_id = %s",
            [request.user.id, cid])
        execute(
            """INSERT INTO saves (user_id, paper_id, collection, note)
               VALUES (%s, %s, %s, %s)
               ON CONFLICT (user_id, paper_id)
               DO UPDATE SET collection = EXCLUDED.collection, note = EXCLUDED.note""",
            [request.user.id, cid, collection, note])
        if existing is None:
            log_event(request.user.id, "save", cid)
            messages.success(request, "Saved to your library.")
        else:
            messages.success(request, "Library entry updated.")
    return redirect("paper_detail", paper_id=cid)


@login_required
def my_library(request):
    uid = request.user.id
    selected = request.GET.get("c", "").strip()
    collections = fetch_all(
        "SELECT collection, COUNT(*) AS n FROM saves WHERE user_id = %s "
        "GROUP BY collection ORDER BY collection", [uid])
    items = fetch_all(
        """SELECT p.id, p.title, p.abstract, p.year, p.authors, p.venue, p.doi, p.url, p.topics,
                  s.collection, s.note, s.saved_at,
                  COALESCE((SELECT canonical_id FROM paper_clusters WHERE paper_id = p.id), p.id) AS cid,
                  (SELECT COUNT(DISTINCT s2.user_id) FROM saves s2
                    JOIN paper_clusters c2 ON c2.paper_id = s2.paper_id
                    WHERE c2.canonical_id = (SELECT canonical_id FROM paper_clusters
                                             WHERE paper_id = p.id)) AS saves
           FROM saves s JOIN papers p ON p.id = s.paper_id
           WHERE s.user_id = %s AND (%s = '' OR s.collection = %s)
           ORDER BY s.saved_at DESC""", [uid, selected, selected])
    smap = _cluster_sources_map([it["cid"] for it in items])
    for it in items:
        _attach_paper_access(it, smap.get(it["cid"], []))
    return render(request, "core/library.html", {
        "items": items, "collections": collections, "selected": selected})


def university_library(request):
    q = request.GET.get("q", "").strip()
    page = _page(request)
    rows = fetch_all(
        """SELECT c.canonical_id AS id, p.title, p.abstract, p.year, p.authors,
                  p.venue, p.doi, p.url, p.topics,
                  COUNT(DISTINCT s.user_id) AS saves
           FROM saves s
           JOIN paper_clusters c ON c.paper_id = s.paper_id
           JOIN papers p ON p.id = c.canonical_id
           WHERE (%s = '' OR p.title ILIKE %s)
           GROUP BY c.canonical_id, p.title, p.abstract, p.year, p.authors,
                    p.venue, p.doi, p.url, p.topics
           ORDER BY saves DESC, p.title
           LIMIT %s OFFSET %s""",
        [q, f"%{q}%", PAGE_SIZE + 1, (page - 1) * PAGE_SIZE])
    has_next = len(rows) > PAGE_SIZE
    items = rows[:PAGE_SIZE]
    smap = _cluster_sources_map([it["id"] for it in items])
    for it in items:
        _attach_paper_access(it, smap.get(it["id"], []))
    return render(request, "core/library_university.html", {
        "items": items, "q": q, "page": page, "prev": page - 1,
        "nxt": page + 1, "has_next": has_next})

# ---------------------------------------------------------------- search (F5)

STOP = {"the", "and", "for", "with", "from", "that", "this", "into", "out",
        "are", "how", "what", "using", "use", "based", "on", "of", "in", "to",
        "a", "an", "is", "by", "our", "your"}


def query_words(q):
    words = re.findall(r"[a-z0-9]+", q.lower())
    return [w for w in words
            if (len(w) >= 3 or any(c.isdigit() for c in w)) and w not in STOP][:8]


def paper_cards(ids):
    if not ids:
        return []
    rows = fetch_all(
        """SELECT p.id, p.title, p.year, p.authors,
                  (SELECT COUNT(DISTINCT s.user_id) FROM saves s
                    JOIN paper_clusters c ON c.paper_id = s.paper_id
                    WHERE c.canonical_id = p.id) AS saves,
                  (SELECT array_agg(DISTINCT ps.source) FROM paper_sources ps
                    JOIN paper_clusters c ON c.paper_id = ps.paper_id
                    WHERE c.canonical_id = p.id) AS sources
           FROM papers p WHERE p.id = ANY(%s)""", [ids])
    by_id = {r["id"]: r for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def find_people(words, top_ids):
    users = fetch_all(
        """SELECT u.id, u.username, u.full_name, u.role, u.interest_tags,
                  u.interests_text, d.name AS department
           FROM users u JOIN departments d ON d.id = u.department_id""")
    saved = {}
    if top_ids:
        saved = {r["user_id"]: r["n"] for r in fetch_all(
            """SELECT s.user_id, COUNT(DISTINCT c.canonical_id) AS n
               FROM saves s JOIN paper_clusters c ON c.paper_id = s.paper_id
               WHERE c.canonical_id = ANY(%s) GROUP BY s.user_id""", [top_ids])}
    stems = [w[:5] for w in words]          # crude stemming: networks ~ network
    out = []
    for u in users:
        text = (" ".join(u["interest_tags"] or []) + " "
                + (u["interests_text"] or "")).lower()
        hits = sum(1 for s in stems if s in text)
        n = saved.get(u["id"], 0)
        score = 3 * hits + n
        if score > 0:
            u["score"], u["hits"], u["saved_n"] = score, hits, n
            out.append(u)
    out.sort(key=lambda x: (-x["score"], x["full_name"] or x["username"]))
    return out[:6]


def find_posts(words):
    if not words:
        return []
    tsq = " | ".join(words)
    doc = "to_tsvector('english', coalesce(p.title, '') || ' ' || p.body)"
    return fetch_all(
        f"""SELECT p.id, p.title, p.body, p.tags, p.created_at,
                   u.username, u.full_name
            FROM posts p JOIN users u ON u.id = p.author_id
            WHERE p.parent_id IS NULL AND u.department_id IS NOT NULL
              AND ({doc} @@ to_tsquery('english', %s) OR p.tags && %s::text[])
            ORDER BY ts_rank_cd({doc}, to_tsquery('english', %s)) DESC,
                     p.created_at DESC
            LIMIT 6""", [tsq, words, tsq])


def unified_search(request):
    q = request.GET.get("q", "").strip()[:200]
    ctx = {"q": q}
    if q:
        from mining.search import connect, search as paper_search  # loads the model
        conn = connect()
        try:
            ids = paper_search(conn, q, k=40, method="hybrid", dedup=True)
        finally:
            conn.close()
        cards = paper_cards(ids)
        words = query_words(q)
        ctx.update({
            "external": cards[:8],
            "library": [p for p in cards if p["saves"] > 0][:8],
            "people": find_people(words, ids[:20]),
            "posts": find_posts(words),
        })
        if request.user.is_authenticated:
            log_event(request.user.id, "search", None, q)
    return render(request, "core/search.html", ctx)

# -------------------------------------------------- trends and monitoring (F7)

def trends(request):
    import datetime as dt
    from mining.monitor import connect as monitor_connect, trending
    raw = request.GET.get("as_of", "")
    try:
        as_of = dt.date.fromisoformat(raw) if raw else None
    except ValueError:
        as_of = None
    conn = monitor_connect()
    try:
        topics, used = trending(conn, as_of)
    finally:
        conn.close()
    alerts = fetch_all(
        "SELECT topic, start_day, end_day, peak_count, peak_score "
        "FROM topic_alerts ORDER BY end_day DESC, peak_score DESC LIMIT 15")
    flags = []
    if getattr(request.user, "role", None) == "admin":
        flags = fetch_all(
            """SELECT u.username, u.full_name, f.reason, f.score,
                      (SELECT COUNT(*) FROM posts
                        WHERE author_id = u.id AND parent_id IS NULL) AS posts
               FROM account_flags f JOIN users u ON u.id = f.user_id
               ORDER BY f.score DESC""")
    return render(request, "core/trends.html", {
        "topics": topics, "used": used, "alerts": alerts, "flags": flags})

# --------------------------------------------------------- research assistant (F8)

@login_required
def assistant(request):
    q = request.GET.get("q", "").strip()[:300]
    ctx = {"q": q}
    if q:
        from mining.assistant import ask
        ctx.update(ask(q))
        log_event(request.user.id, "search", None, q)
    return render(request, "core/assistant.html", ctx)