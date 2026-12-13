"""
Forms for user registration and profile editing.
RegisterForm extends UserCreationForm so Django's built-in password
validators and double-entry check are inherited for free.
"""

import re
from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import AuthenticationForm, UserCreationForm

from .models import Profile

User = get_user_model()

GMAIL_LOCAL_RE = re.compile(r'^[a-z0-9](?:[a-z0-9._+-]{0,62}[a-z0-9])?$')


def validate_gmail_address(raw_email):
    """Validate and normalize a Gmail-only email address (@gmail.com)."""
    email = (raw_email or '').strip().lower()
    if not email:
        raise forms.ValidationError('Please enter your Gmail username.')
    if '@' not in email:
        raise forms.ValidationError('Only @gmail.com email addresses are allowed.')
    local_part, domain = email.rsplit('@', 1)
    if domain != 'gmail.com':
        raise forms.ValidationError('Only @gmail.com email addresses are allowed.')
    if '..' in local_part or not GMAIL_LOCAL_RE.match(local_part):
        raise forms.ValidationError('Enter a valid Gmail username (letters, numbers, and dots).')
    return f'{local_part}@gmail.com'


class RegisterForm(UserCreationForm):
    """Registration form that creates a User and a Profile together.

    Fields beyond the standard UserCreationForm:
    - first_name, last_name: stored on the User model.
    - email: required and must be unique across all users.
    - user_type, college_department, contact_number: stored on Profile.
    """

    first_name = forms.CharField(
        max_length=150,
        required=True,
        label='First Name',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'First name',
            'autocomplete': 'given-name',
        }),
    )
    last_name = forms.CharField(
        max_length=150,
        required=True,
        label='Last Name',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Last name',
            'autocomplete': 'family-name',
        }),
    )
    email = forms.EmailField(
        required=True,
        label='Email Address',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'you@example.com',
            'autocomplete': 'email',
        }),
    )
    user_type = forms.ChoiceField(
        choices=Profile.USER_TYPES,
        required=True,
        label='User Type',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    college_department = forms.ChoiceField(
        choices=[('', 'Select College / Department')] + Profile.COLLEGE_CHOICES,
        required=True,
        label='College / Department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )
    contact_number = forms.CharField(
        max_length=20,
        required=False,
        label='Contact Number',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': '09xxxxxxxxx',
            'autocomplete': 'tel',
        }),
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = [
            'username', 'first_name', 'last_name', 'email',
            'user_type', 'college_department', 'contact_number',
            'password1', 'password2',
        ]
        widgets = {
            'username': forms.TextInput(attrs={
                'class': 'form-control',
                'placeholder': 'Choose a username',
                'autocomplete': 'username',
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Apply Bootstrap class to the inherited password fields
        self.fields['password1'].widget.attrs.update({
            'class': 'form-control',
            'placeholder': 'Create a password',
            'autocomplete': 'new-password',
            'id': 'id_password1',
        })
        self.fields['password2'].widget.attrs.update({
            'class': 'form-control',
            'placeholder': 'Confirm your password',
            'autocomplete': 'new-password',
            'id': 'id_password2',
        })

    def clean_username(self):
        """Reject duplicate usernames case-insensitively (MariaDB collation is CI)."""
        username = self.cleaned_data.get('username', '').strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('A user with that username already exists.')
        return username

    def clean_email(self):
        """Enforce @gmail.com domain and reject duplicate email addresses."""
        email = validate_gmail_address(self.cleaned_data.get('email'))
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                'An account with this Gmail address already exists.'
            )
        return email


class ProfileEditForm(forms.ModelForm):
    """Form for editing the user's basic info (name) and Profile fields.

    email and user_type are intentionally excluded — they are locked after
    registration and displayed as read-only in the template.
    The form is backed by Profile but we also update User fields (name)
    in the view using save(commit=False) so the two records stay in sync.
    """

    first_name = forms.CharField(
        max_length=150,
        required=True,
        label='First Name',
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    last_name = forms.CharField(
        max_length=150,
        required=False,
        label='Last Name',
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    college_department = forms.ChoiceField(
        choices=[('', 'Select College / Department')] + Profile.COLLEGE_CHOICES,
        required=True,
        label='College / Department',
        widget=forms.Select(attrs={'class': 'form-select'}),
    )

    class Meta:
        model = Profile
        fields = ['college_department', 'contact_number']
        widgets = {
            'contact_number': forms.TextInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        # Pre-populate User fields from the User instance passed in
        if user:
            self.fields['first_name'].initial = user.first_name
            self.fields['last_name'].initial = user.last_name
        self._user = user

    def clean_username(self):
        """Reject duplicate usernames case-insensitively (MariaDB collation is CI)."""
        username = self.cleaned_data.get('username', '').strip()
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError('A user with that username already exists.')
        return username


class CustomAuthenticationForm(AuthenticationForm):
    """Extend AuthenticationForm to show a clear inactive-account message
    when a deactivated user enters their correct password.
    """

    def clean(self):
        try:
            return super().clean()
        except forms.ValidationError:
            username = self.cleaned_data.get('username')
            password = self.cleaned_data.get('password')
            if username and password:
                user = User.objects.filter(username=username).first()
                if user and not user.is_active and user.check_password(password):
                    self.confirm_login_allowed(user)
            raise


class ForgotPasswordEmailForm(forms.Form):
    """Step 1 of Forgot Password: Gmail-only email lookup."""

    email = forms.CharField(
        required=True,
        label='Gmail Address',
        widget=forms.HiddenInput(),
    )

    def clean_email(self):
        return validate_gmail_address(self.cleaned_data.get('email'))


class VerificationCodeForm(forms.Form):
    """Shared 6-digit verification code entry form for registration & password reset."""

    code = forms.CharField(
        max_length=6,
        min_length=6,
        required=True,
        label='Verification Code',
        widget=forms.TextInput(attrs={
            'class': 'form-control text-center fw-bold fs-4',
            'placeholder': '000000',
            'maxlength': '6',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code',
            'pattern': '[0-9]{6}',
        }),
    )

    def clean_code(self):
        code = (self.cleaned_data.get('code') or '').strip().replace(' ', '')
        if not code.isdigit() or len(code) != 6:
            raise forms.ValidationError('Please enter the 6-digit verification code.')
        return code
