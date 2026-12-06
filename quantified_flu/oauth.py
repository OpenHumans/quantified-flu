import secrets


def new_oauth_state(request, session_key):
    """
    Return a random OAuth state for a flow this session starts, and keep it in
    the session for the callback to check.
    """
    state = secrets.token_urlsafe(32)
    request.session[session_key] = state
    return state


def oauth_state_matches(request, session_key):
    """
    Whether the callback's state is the one this session's flow started with.
    The stored state is used up either way.
    """
    expected = request.session.pop(session_key, None)
    state = request.GET.get("state") or ""
    return bool(expected) and secrets.compare_digest(state, expected)
