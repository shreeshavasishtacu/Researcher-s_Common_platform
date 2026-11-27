from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.db import models


class UserManager(BaseUserManager):
    def create_user(self, username, email, password=None, **extra):
        if not username or not email:
            raise ValueError("username and email are required")
        user = self.model(username=username,
                          email=self.normalize_email(email), **extra)
        user.set_password(password)
        user.save(using=self._db)
        return user


class User(AbstractBaseUser):
    ROLES = [("student", "Student"), ("faculty", "Faculty"),
             ("researcher", "Researcher"), ("admin", "Admin")]

    username = models.CharField(max_length=150, unique=True)
    email = models.CharField(max_length=254, unique=True)
    role = models.CharField(max_length=20, choices=ROLES, default="student")
    department_id = models.IntegerField(null=True, blank=True)
    full_name = models.TextField(blank=True, null=True)
    interests_text = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    is_synthetic = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = UserManager()
    USERNAME_FIELD = "username"
    REQUIRED_FIELDS = ["email"]

    class Meta:
        db_table = "users"
        managed = False      # the table already exists; Django must not touch it