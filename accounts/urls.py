"""
URL patterns for the accounts app.
Handles registration, login, logout, and user profile.
"""

from django.urls import path
from . import views

app_name = 'accounts'

urlpatterns = [
    path('register/', views.register, name='register'),
    path('register/verify/', views.register_verify, name='register_verify'),
    path('login/', views.CustomLoginView.as_view(), name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('forgot-password/', views.forgot_password, name='forgot_password'),
    path('forgot-password/verify/', views.forgot_password_verify, name='forgot_password_verify'),
    path('forgot-password/reset/', views.forgot_password_reset, name='forgot_password_reset'),
    path('profile/', views.profile, name='profile'),
    path('profile/password/', views.CustomPasswordChangeView.as_view(), name='password_change'),
]
