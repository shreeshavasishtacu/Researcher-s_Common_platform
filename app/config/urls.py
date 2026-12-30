from django.conf import settings
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from core import admin_views, trend_views, views

A = settings.ADMIN_PATH

urlpatterns = [
    path("", views.feed, name="home"),
    path("feed/", views.feed, name="feed"),
    path("register/", views.register, name="register"),
    path("login/", LoginView.as_view(template_name="core/login.html",
                                     redirect_authenticated_user=True,
                                     authentication_form=admin_views.MemberAuthForm),
         name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("members/", views.members, name="members"),
    path("members/<str:username>/", views.member_detail, name="member_detail"),
    path("members/<str:username>/follow/", views.follow_user, name="follow_user"),
    path("profile/edit/", views.profile_edit, name="profile_edit"),
    path("topics/follow/", views.follow_topic, name="follow_topic"),
    path("topics/unfollow/", views.unfollow_topic, name="unfollow_topic"),
    path("posts/", views.posts_all, name="posts_all"),
    path("posts/new/", views.post_new, name="post_new"),
    path("posts/<int:post_id>/", views.post_detail, name="post_detail"),
    path("posts/<int:post_id>/comment/", views.add_comment, name="add_comment"),
    path("posts/<int:post_id>/upvote/", views.toggle_upvote, name="toggle_upvote"),
    path("papers/<int:paper_id>/", views.paper_detail, name="paper_detail"),
    path("papers/<int:paper_id>/save/", views.paper_save, name="paper_save"),
    path("library/", views.my_library, name="my_library"),
    path("library/university/", views.university_library, name="university_library"),
    path("search/", views.unified_search, name="search"),
    path("assistant/", views.assistant, name="assistant"),
    path("trends/", trend_views.trends, name="trends"),
    path(f"{A}/login/", admin_views.AdminLoginView.as_view(), name="admin_login"),
    path(f"{A}/", admin_views.admin_home, name="admin_home"),
    path(f"{A}/analytics/", admin_views.admin_analytics, name="admin_analytics"),
    path(f"{A}/analytics/refresh/", admin_views.admin_analytics_refresh,
         name="admin_analytics_refresh"),
    path(f"{A}/users/", admin_views.admin_users, name="admin_users"),
    path(f"{A}/users/<int:user_id>/", admin_views.admin_user_action,
         name="admin_user_action"),
    path(f"{A}/flags/", admin_views.admin_flags, name="admin_flags"),
    path(f"{A}/flags/<int:user_id>/", admin_views.admin_flag_action,
         name="admin_flag_action"),
    path(f"{A}/monitor/", admin_views.admin_run_monitor, name="admin_run_monitor"),
    path(f"{A}/posts/", admin_views.admin_posts, name="admin_posts"),
    path(f"{A}/posts/<int:post_id>/delete/", admin_views.admin_post_delete,
         name="admin_post_delete"),
]