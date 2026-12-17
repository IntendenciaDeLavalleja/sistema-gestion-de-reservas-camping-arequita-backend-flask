from functools import wraps

from flask import abort
from flask_login import current_user, login_required


def superuser_required(view):
    @wraps(view)
    @login_required
    def protected_view(*args, **kwargs):
        if not current_user.is_superuser:
            abort(403)
        return view(*args, **kwargs)

    return protected_view
