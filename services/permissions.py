from authentication.models import User


# ─────────────────────────────────────────────────────────────
# COMPLAINT ACTIONS
# ─────────────────────────────────────────────────────────────

def can_submit_complaint(user) -> bool:
    """Citizens and activists can submit complaints. Officers cannot -
    they're on the receiving end, not the reporting end."""
    if user is None or not user.is_authenticated:
        return False
    return user.role == User.Role.CITIZEN or (user.role == User.Role.ACTIVIST and user.is_verified_activist)


def can_vote(user) -> bool:
    """Officers can't vote on complaints in their own (or any) department -
    keeps priority scoring free of official bias."""
    if user is None or not user.is_authenticated:
        return False
    return user.role != User.Role.OFFICER


def can_view_department_dashboard(user, department) -> bool:
    """Officers only see their own department's queue. Activists get
    cross-department visibility (see can_view_cross_department below)."""
    if user is None or not user.is_authenticated:
        return False
    if user.role == User.Role.OFFICER:
        return user.department_id == department.id
    if user.role == User.Role.ACTIVIST and user.is_verified_activist:
        return True
    return False


def can_resolve_complaint(user, complaint) -> bool:
    """Only an officer belonging to the complaint's assigned department
    can mark it resolved."""
    if user is None or not user.is_authenticated:
        return False
    return (
        user.role == User.Role.OFFICER
        and complaint.department_id == user.department_id
    )


def can_view_cross_department_accountability(user) -> bool:
    """The 'activist accountability view' (which officer's resolutions
    keep recurring) - this is the activist's special power, and also
    useful for an admin/judge demo login."""
    if user is None or not user.is_authenticated:
        return False
    return user.role == User.Role.ACTIVIST and user.is_verified_activist


# ─────────────────────────────────────────────────────────────
# COMMENT THREAD / ACTIVIST CHAT ACTIONS
# ─────────────────────────────────────────────────────────────

def can_reply_in_thread(user, complaint) -> bool:
    """Officers can reply on complaints routed to their department.
    Activists can reply on any complaint they've chosen to highlight.
    Plain citizens do NOT get a direct line to officers - that's the
    activist's differentiated feature."""
    if user is None or not user.is_authenticated:
        return False
    if user.role == User.Role.OFFICER:
        return complaint.department_id == user.department_id
    if user.role == User.Role.ACTIVIST and user.is_verified_activist:
        return True
    return False


def can_highlight_complaint(user) -> bool:
    """Starting a new one-to-one thread with an authority - activist-only."""
    if user is None or not user.is_authenticated:
        return False
    return user.role == User.Role.ACTIVIST and user.is_verified_activist


# ─────────────────────────────────────────────────────────────
# CONVENIENCE: a single dict, handy for exposing "what can I do"
# to the frontend right after login (drives which buttons render)
# ─────────────────────────────────────────────────────────────

def get_permission_summary(user) -> dict:
    """
    Call this once after login/identify and cache on the frontend -
    avoids the UI having to guess which buttons to show.
    """
    if user is None or not user.is_authenticated:
        return {
            "can_submit_complaint": False,   # anonymous allowed in MVP
            "can_vote": False,
            "can_view_department_dashboard": False,
            "can_reply_in_thread": False,
            "can_highlight_complaint": False,
            "can_view_cross_department_accountability": False,
        }

    return {
        "can_submit_complaint": can_submit_complaint(user),
        "can_vote": can_vote(user),
        "can_view_department_dashboard": user.role == User.Role.OFFICER
        or (user.role == User.Role.ACTIVIST and user.is_verified_activist),
        "can_reply_in_thread": user.role in (User.Role.OFFICER, User.Role.ACTIVIST),
        "can_highlight_complaint": can_highlight_complaint(user),
        "can_view_cross_department_accountability": can_view_cross_department_accountability(user),
    }