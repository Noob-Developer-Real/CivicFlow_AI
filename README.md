# Civic Flow AI

Civic Flow is a Django 5.2 civic complaint demo for Delhi. Residents submit issues, the system routes them to an authority, departments update work, citizens confirm repairs, activists follow public issues, and public analytics remain visible.

## Stack

- Python 3.11 and Django 5.2
- Django REST Framework
- SQLite
- Django Templates
- Leaflet and OpenStreetMap
- RapidFuzz
- Optional Gemini classification
- Optional Cloudinary image storage

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python manage.py migrate
python manage.py seed_departments
python manage.py seed_demo
python manage.py runserver 127.0.0.1:8000
```

Open `http://127.0.0.1:8000/`.

## Demo accounts

All demo accounts use the password `Demo1234!`.

| Role | Username |
|---|---|
| Admin | `admin` |
| Citizen | `demo-citizen` |
| Activist | `demo-activist` |
| Roads officer | `officer-roads` |
| Delhi Jal Board officer | `officer-delhi_jal_board` |
| Sanitation officer | `officer-sanitation` |
| BSES Rajdhani officer | `officer-bses-rajdhani` |
| NDMC civic officer | `officer-ndmc-civic-services` |

Authority login: `http://127.0.0.1:8000/department/login/`
Django Admin: `http://127.0.0.1:8000/admin/`

## Main pages

- `/` - public landing and recent issues
- `/reports/` - public issue explorer
- `/report/` - citizen report form
- `/my-reports/` - citizen report list
- `/analytics/` - public analytics
- `/department/` - assigned department CRM queue
- `/department/inbox/` - authority conversations
- `/activist/inbox/` - verified activist conversations
- `/activist/application/` - activist verification application
- `/departments/register/` - authority registration
- `/admin/` - Django administration

## Core workflow

1. A citizen submits a report with category, location, and optional evidence.
2. The system suggests a department and possible duplicate CivicIssues.
3. The reporting citizen explicitly confirms duplicate linking.
4. An assigned officer moves the issue to in progress.
5. The officer submits resolution evidence and an after-photo.
6. The reporting citizen confirms fixed or rejects and reopens.
7. Public comments, timeline updates, and public conversation messages remain visible.

## Reset and seed commands

```bash
python manage.py reset_demo
python manage.py seed_demo
python manage.py repair_activist_verification
python manage.py repair_approved_authorities
```

`seed_demo` is intended for local demos. It creates realistic Delhi authorities, reports, users, timelines, public chat, and image data.

## Environment variables

Copy `.env.example` to `.env`. Core local setup requires only Django debug/host settings; Gemini and Cloudinary are optional.

- `DJANGO_DEBUG`
- `DJANGO_SECRET_KEY`
- `DJANGO_ALLOWED_HOSTS`
- `DJANGO_CSRF_TRUSTED_ORIGINS`
- `GEMINI_API_KEY`
- `GEMINI_MODEL`
- `GEMINI_TIMEOUT_SECONDS`
- `DUPLICATE_MATCH_RADIUS_METERS`
- `DUPLICATE_MIN_TEXT_SIMILARITY`
- `COGNEE_API_KEY`
- `COGNEE_SYNC_ENABLED`
- `CLOUDINARY_CLOUD_NAME`
- `CLOUDINARY_API_KEY`
- `CLOUDINARY_API_SECRET`

## Validation

```bash
python manage.py makemigrations --check
python manage.py test complaints.tests --verbosity 1
python manage.py check
```
