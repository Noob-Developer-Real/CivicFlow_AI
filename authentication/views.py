import json

from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

User = get_user_model()


def _request_data(request):
	try:
		return json.loads(request.body or b"{}")
	except (json.JSONDecodeError, UnicodeDecodeError):
		return None


def _user_payload(user):
	return {
		"id": user.pk,
		"username": user.username,
		"email": user.email,
		"role": user.role,
		"department": user.department.name if user.department_id else None,
		"is_verified_activist": user.is_verified_activist,
		"is_activist": user.is_activist,
	}


@require_GET
@ensure_csrf_cookie
def csrf_token(request):
	return JsonResponse({"csrfToken": get_token(request)})


@require_POST
@csrf_protect
def register(request):
	data = _request_data(request)
	if not isinstance(data, dict):
		return JsonResponse({"error": "Expected a JSON object."}, status=400)

	username = str(data.get("username", "")).strip()
	email = str(data.get("email", "")).strip().lower()
	password = data.get("password", "")
	if not username or not email or not isinstance(password, str):
		return JsonResponse({"error": "Username, email, and password are required."}, status=400)
	if User.objects.filter(username__iexact=username).exists():
		return JsonResponse({"error": "That username is already in use."}, status=400)
	if User.objects.filter(email__iexact=email).exists():
		return JsonResponse({"error": "That email is already in use."}, status=400)

	try:
		validate_email(email)
		for validator in User._meta.get_field("username").validators:
			validator(username)
		validate_password(password)
	except ValidationError as error:
		return JsonResponse({"error": list(error.messages)}, status=400)
	try:
		with transaction.atomic():
			user = User.objects.create_user(username=username, email=email, password=password)
	except IntegrityError:
		return JsonResponse({"error": "That username or email is already in use."}, status=400)

	login(request, user)
	return JsonResponse({"user": _user_payload(user)}, status=201)


@require_POST
@csrf_protect
def session_login(request):
	data = _request_data(request)
	if not isinstance(data, dict):
		return JsonResponse({"error": "Expected a JSON object."}, status=400)

	identifier = str(data.get("username", "")).strip()
	password = data.get("password", "")
	if not identifier or not isinstance(password, str):
		return JsonResponse({"error": "Username and password are required."}, status=400)

	username = identifier
	user_by_email = User.objects.filter(email__iexact=identifier).only("username").first()
	if user_by_email:
		username = user_by_email.username
	user = authenticate(request, username=username, password=password)
	if user is None:
		return JsonResponse({"error": "Invalid username/email or password."}, status=401)

	login(request, user)
	return JsonResponse({"user": _user_payload(user)})


@require_GET
def session_me(request):
	if not request.user.is_authenticated:
		return JsonResponse({"user": None}, status=401)
	return JsonResponse({"user": _user_payload(request.user)})


@require_POST
@csrf_protect
def session_logout(request):
	logout(request)
	return JsonResponse({"success": True})
