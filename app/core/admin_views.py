from functools import wraps

from django import forms
from django.contrib import messages
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView
from django.core.cache import cache
from django.http import Http404, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .db import execute, fetch_all, fetch_one

ROLES = ["student", "faculty", "researcher", "admin"]
MAX_ATTEMPTS = 5
LOCK_SECONDS = 900


class MemberAuthForm(AuthenticationForm):
    """Member sign-in. Admin accounts get the same message as a wrong password."""

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if getattr(user, "role", "") == "admin":
            raise forms.ValidationError(
                self.error_messages["invalid_login"], code="invalid_login",
                params={"username": self.username_field.verbose_name})


class AdminAuthForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if getattr(user, "role", "") != "admin":
            raise forms.ValidationError(
                "This sign-in is for administrators only.", code="not_admin")


class AdminLoginView(LoginView):
    template_name = "core/admin_login.html"
    authentication_form = AdminAuthForm

    def get_default_redirect_url(self):
        return reverse("admin_home")

    def _key(self, request):
        return "adminlogin:" + request.META.get("REMOTE_ADDR", "unknown")

    def post(self, request, *args, **kwargs):
        if cache.get(self._key(request), 0) >= MAX_ATTEMPTS:
            return HttpResponse("Too many failed attempts. Try again in 15 minutes.",
                                status=429)
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        key = self._key(self.request)
        cache.set(key, cache.get(key, 0) + 1, LOCK_SECONDS)
        return super().form_invalid(form)

    def form_valid(self, form):
        cache.delete(self._key(self.request))
        return super().form_valid(form)


def admin_required(view):
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        if not (request.user.is_authenticated
                and getattr(request.user, "role", "") == "admin"):
            raise Http404                      # do not reveal that this exists
        return view(request, *args, **kwargs)
    return wrapper


def page(request, template, **ctx):
    return render(request, template, ctx)


def back(request, default):
    nxt = request.POST.get("next", "")
    if nxt and url_has_allowed_host_and_scheme(nxt, allowed_hosts={request.get_host()}):
        return redirect(nxt)
    return redirect(default)


@admin_required
def admin_home(request):
    stats = fetch_one("""SELECT
        (SELECT COUNT(*) FROM users) AS accounts,
        (SELECT COUNT(*) FROM users WHERE is_active) AS active,
        (SELECT COUNT(*) FROM account_flags) AS flagged,
        (SELECT COUNT(*) FROM posts WHERE parent_id IS NULL) AS posts,
        (SELECT COUNT(*) FROM posts WHERE parent_id IS NOT NULL) AS comments,
        (SELECT COUNT(*) FROM saves) AS saves,
        (SELECT COUNT(*) FROM papers) AS papers,
        (SELECT COUNT(*) FROM events WHERE ts > now() - interval '7 days') AS events_7d""")
    flags = fetch_all("""SELECT u.username, u.full_name, f.reason
                         FROM account_flags f JOIN users u ON u.id = f.user_id
                         ORDER BY f.score DESC LIMIT 5""")
    alerts = fetch_all("SELECT topic, start_day, end_day, peak_count FROM topic_alerts "
                       "ORDER BY end_day DESC LIMIT 5")
    return page(request, "core/admin_home.html", stats=stats, flags=flags, alerts=alerts)


@admin_required
def admin_users(request):
    q = request.GET.get("q", "").strip()
    role = request.GET.get("role", "").strip()
    like = f"%{q}%"
    rows = fetch_all("""SELECT u.id, u.username, u.full_name, u.email, u.role,
                               u.is_active, u.is_synthetic, d.name AS department,
                               (SELECT COUNT(*) FROM posts p WHERE p.author_id = u.id) AS posts,
                               EXISTS (SELECT 1 FROM account_flags f
                                       WHERE f.user_id = u.id) AS flagged
                        FROM users u LEFT JOIN departments d ON d.id = u.department_id
                        WHERE (%s = '' OR u.username ILIKE %s OR u.full_name ILIKE %s
                               OR u.email ILIKE %s)
                          AND (%s = '' OR u.role = %s)
                        ORDER BY u.id LIMIT 200""", [q, like, like, like, role, role])
    return page(request, "core/admin_users.html", users=rows, q=q, role=role, roles=ROLES)


@admin_required
@require_POST
def admin_user_action(request, user_id):
    action = request.POST.get("action", "")
    if action == "deactivate" and user_id == request.user.id:
        messages.error(request, "You cannot deactivate your own account.")
    elif action == "deactivate":
        execute("UPDATE users SET is_active = FALSE WHERE id = %s", [user_id])
        messages.success(request, "Account deactivated.")
    elif action == "activate":
        execute("UPDATE users SET is_active = TRUE WHERE id = %s", [user_id])
        messages.success(request, "Account reactivated.")
    elif action == "remove_posts":
        n = execute("DELETE FROM posts WHERE author_id = %s", [user_id])
        messages.success(request, f"Removed {n} post(s) and comment(s) by this account.")
    return back(request, reverse("admin_users"))


@admin_required
def admin_flags(request):
    rows = fetch_all("""SELECT u.id, u.username, u.full_name, u.is_active, f.reason,
                               f.score,
                               (SELECT COUNT(*) FROM posts p WHERE p.author_id = u.id) AS posts
                        FROM account_flags f JOIN users u ON u.id = f.user_id
                        ORDER BY f.score DESC""")
    return page(request, "core/admin_flags.html", flags=rows)


@admin_required
@require_POST
def admin_flag_action(request, user_id):
    action = request.POST.get("action", "")
    if action == "dismiss":
        execute("DELETE FROM account_flags WHERE user_id = %s", [user_id])
        messages.success(request, "Flag dismissed.")
    elif action == "remove" and user_id != request.user.id:
        execute("DELETE FROM posts WHERE author_id = %s", [user_id])
        execute("UPDATE users SET is_active = FALSE WHERE id = %s", [user_id])
        messages.success(request, "Account deactivated and its posts removed.")
    return redirect("admin_flags")


@admin_required
@require_POST
def admin_run_monitor(request):
    from mining.monitor import connect, run
    conn = connect()
    try:
        feats, flagged, spikes = run(conn)
    finally:
        conn.close()
    messages.success(request, f"Monitoring finished: {len(flagged)} accounts flagged, "
                              f"{len(spikes)} spike alerts.")
    return redirect("admin_flags")


@admin_required
def admin_posts(request):
    q = request.GET.get("q", "").strip()
    like = f"%{q}%"
    rows = fetch_all("""SELECT p.id, p.parent_id, p.title, p.body, p.created_at, u.username
                        FROM posts p JOIN users u ON u.id = p.author_id
                        WHERE (%s = '' OR p.body ILIKE %s OR p.title ILIKE %s
                               OR u.username ILIKE %s)
                        ORDER BY p.created_at DESC LIMIT 50""", [q, like, like, like])
    return page(request, "core/admin_posts.html", posts=rows, q=q)


@admin_required
@require_POST
def admin_post_delete(request, post_id):
    if execute("DELETE FROM posts WHERE id = %s", [post_id]):
        messages.success(request, "Deleted. Any replies under it were removed too.")
    return back(request, reverse("admin_posts"))


@admin_required
def admin_analytics(request):
    from mining import analytics
    from mining.monitor import connect
    view = request.GET.get("view", "overview")
    if view not in analytics.VIEWS:
        view = "overview"
    data, built, held, analytics_error = {}, None, {"activity": 0, "posts": 0}, ""
    try:
        conn = connect()
        try:
            built = analytics.ensure_fresh(conn)
        finally:
            conn.close()
        with analytics.Warehouse() as w:
            data = analytics.VIEWS[view](w, request.GET)
            held = w.q("SELECT (SELECT COUNT(*) FROM fact_paper_activity) AS activity, "
                       "(SELECT COUNT(*) FROM fact_posts) AS posts")[0]
    except Exception as exc:
        analytics_error = f"Unable to load analytics warehouse: {exc}"
    live = fetch_one("""SELECT
        (SELECT COUNT(*) FROM users WHERE department_id IS NOT NULL
                                      AND role <> 'admin') AS members,
        (SELECT COUNT(*) FROM posts) AS posts,
        (SELECT COUNT(*) FROM saves) AS saves,
        (SELECT COUNT(*) FROM events WHERE ts > now() - interval '24 hours') AS events_24h""")
    return page(request, "core/admin_analytics.html", view=view, data=data, built=built,
                live=live, held=held, tabs=analytics.TABS,
                max_age_min=analytics.max_age() // 60,
                analytics_error=analytics_error)


@admin_required
@require_POST
def admin_analytics_refresh(request):
    from mining import analytics
    from mining.monitor import connect
    try:
        conn = connect()
        try:
            counts = analytics.build(conn)
        finally:
            conn.close()
        messages.success(request, "Analytics refreshed: "
                                  + ", ".join(f"{k.replace('_', ' ')} {v}"
                                              for k, v in counts.items() if k.startswith("fact")))
    except Exception as exc:
        messages.error(request, f"Analytics refresh failed: {exc}")
    return back(request, reverse("admin_analytics"))