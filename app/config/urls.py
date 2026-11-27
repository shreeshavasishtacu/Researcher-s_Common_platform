from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from core import views

urlpatterns = [
    path("", views.home, name="home"),
    path("register/", views.register, name="register"),
    path("login/", LoginView.as_view(template_name="core/login.html",redirect_authenticated_user=True),name="login"),
    path("logout/", LogoutView.as_view(), name="logout"),
    path("members/", views.members, name="members"),
    path("members/<str:username>/", views.member_detail, name="member_detail"),
    path("members/<str:username>/follow/", views.follow_user, name="follow_user"),
    path("profile/edit/", views.profile_edit, name="profile_edit"),
    path("topics/follow/", views.follow_topic, name="follow_topic"),
    path("topics/unfollow/", views.unfollow_topic, name="unfollow_topic"),
    path("feed/", views.feed, name="feed"),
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
    path("trends/", views.trends, name="trends"),
]
