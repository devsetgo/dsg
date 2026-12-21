# -*- coding: utf-8 -*-
"""
This module, `users.py`, is designed to handle user management and authentication within a web application. It provides functionalities for user registration, login, profile management, and OAuth2 callbacks, specifically focusing on GitHub as an authentication provider. Utilizing FastAPI for routing, this module defines API endpoints for the aforementioned functionalities and integrates with external authentication services and the application's database for user data storage and retrieval.

Author:
    Mike Ryan

License:
    MIT License

Dependencies:
    - fastapi: For creating API routes and handling HTTP requests.
    - sqlalchemy: For database interactions.
    - oauthlib: For OAuth2 authentication flows.
    - httpx: For making HTTP requests to external services.
    - db_tables: Contains the SQLAlchemy table definitions for user data.
    - functions.auth: Includes utility functions for authentication processes, such as token generation and verification.
    - resources: Provides access to common resources like database operations (`db_ops`) and configuration settings.

API Endpoints:
    - POST "/register": Registers a new user with the provided credentials.
    - POST "/login": Authenticates a user and returns a session token.
    - GET "/profile": Retrieves the profile information of the currently authenticated user.
    - GET "/callback": Handles the OAuth2 callback from GitHub, facilitating user authentication via GitHub accounts.
    - GET "/edit-user": Displays a form for editing user information.
    - POST "/edit-user": Processes the form data submitted for editing user information.
    - GET "/logout": Logs out the currently authenticated user.
    - GET "/password-change": Displays a form for changing the user's password.
    - POST "/password-change": Processes the form data submitted for changing the user's password.
    - GET "/github-login": Initiates the GitHub OAuth2 login flow.
    - GET "/github-callback": Handles the callback from GitHub after successful authentication.


Usage:
    This module is intended to be used as part of a larger FastAPI application. It can be mounted as a router to handle user-related routes, providing a RESTful API for user management and authentication.
"""

from datetime import datetime, timedelta

from dsg_lib.common_functions.email_validation import validate_email_address
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi_sso.sso.github import GithubSSO
from loguru import logger
from sqlalchemy import Select

from ..db_tables import Notes, Users  # JobApplications,
from ..functions.date_functions import TIMEZONES as timezones
from ..functions.login_required import check_login
from ..functions.models import RoleEnum
from ..resources import db_ops, templates
from ..settings import settings

router = APIRouter()


def _safe_record(result):
    """Return result when it is a genuine ORM object; None otherwise.

    dsg_lib db_ops methods return a plain dict on certain database errors instead
    of raising an exception, so a bare `is None` check is not sufficient.
    """
    return result if result is not None and not isinstance(result, dict) else None


DEFAULT_MOOD_TAKEAWAY_MONTHS = 3
MIN_MOOD_TAKEAWAY_MONTHS = 1
MAX_MOOD_TAKEAWAY_MONTHS = 12


@router.get("/edit-user", response_class=HTMLResponse)
async def edit_user(
    request: Request,
    user_info: dict = Depends(check_login),
):
    user_identifier = user_info["user_identifier"]
    user_info["timezone"]
    user_info["is_admin"]

    query = Select(Users).where(Users.pkid == user_identifier)
    user = _safe_record(await db_ops.read_one_record(query=query))

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    user = user.to_dict()

    roles = user.get("roles") or {}
    user["mood_takeaway_months"] = roles.get(
        "mood_takeaway_months", DEFAULT_MOOD_TAKEAWAY_MONTHS
    )

    context = {"page": "user", "user": user, "timezones": timezones}

    response = templates.TemplateResponse(
        request=request, name="/users/user_edit.html", context=context
    )

    return response


@router.post("/edit-user")
async def edit_user_post(
    request: Request,
    user_info: dict = Depends(check_login),
):
    request.session.pop("error-message", None)
    form = await request.form()

    user_identifier = user_info["user_identifier"]
    user_timezone = user_info["timezone"]
    errors = []

    first_name = form["first_name"]
    if len(first_name) < 2:
        errors.append("First name is too short")

    last_name = form["last_name"]
    if len(last_name) < 2:
        errors.append("Last name is too short")

    email = form["email"]

    email_validation = validate_email_address(email, check_deliverability=True)

    if email_validation["valid"] is False:
        errors.append(email_validation["error"])

    user_timezone = form["my_timezone"]
    if user_timezone not in timezones:
        errors.append("Invalid timezone")

    mood_takeaway_months_raw = form.get(
        "mood_takeaway_months", str(DEFAULT_MOOD_TAKEAWAY_MONTHS)
    )
    try:
        mood_takeaway_months = int(mood_takeaway_months_raw)
    except (TypeError, ValueError):
        mood_takeaway_months = DEFAULT_MOOD_TAKEAWAY_MONTHS
        errors.append("Mood takeaway months must be a number")

    if not (
        MIN_MOOD_TAKEAWAY_MONTHS <= mood_takeaway_months <= MAX_MOOD_TAKEAWAY_MONTHS
    ):
        errors.append(
            f"Mood takeaway months must be between {MIN_MOOD_TAKEAWAY_MONTHS} and {MAX_MOOD_TAKEAWAY_MONTHS}"
        )

    if errors:
        request.session["error-message"] = errors
        return RedirectResponse(url="/users/edit-user", status_code=303)

    current_user = _safe_record(
        await db_ops.read_one_record(
            query=Select(Users).where(Users.pkid == user_identifier)
        )
    )
    current_roles = (current_user.roles or {}) if current_user else {}
    updated_roles = dict(current_roles)
    updated_roles["mood_takeaway_months"] = mood_takeaway_months

    update = await db_ops.update_one(
        table=Users,
        new_values={
            "first_name": first_name,
            "last_name": last_name,
            "email": email,
            "my_timezone": user_timezone,
            "roles": updated_roles,
        },
        record_id=user_identifier,
    )
    if user_timezone != user_info["timezone"]:
        request.session["timezone"] = user_timezone
    request.session["mood_takeaway_months"] = mood_takeaway_months
    request.session["roles"] = updated_roles
    message = "User updated successfully"

    logger.debug(f"User update: {update}")
    request.session["message"] = message

    response = RedirectResponse(url="/users/user-info", status_code=303)
    return response


@router.get("/logout")
async def logout(request: Request):
    user_identifier = request.session.get("user_identifier", None)
    request.session.clear()
    logger.info(f"Users {user_identifier} logged out")
    return RedirectResponse(url="/", status_code=status.HTTP_303_SEE_OTHER)


# get user information endpoint
@router.get("/user-info", response_class=HTMLResponse)
async def get_user_info(
    request: Request, message: dict = None, user_info: dict = Depends(check_login)
):
    user_identifier = user_info["user_identifier"]
    user_info["timezone"]
    user_info["is_admin"]

    query = Select(Users).where(Users.pkid == user_identifier)
    user = _safe_record(await db_ops.read_one_record(query=query))

    if user is None:
        raise HTTPException(status_code=404, detail="User not found")

    user = user.to_dict()

    notes_query = Select(Notes).where(Notes.user_id == user_identifier)
    notes_count = await db_ops.count_query(query=notes_query)

    # job_app_query = Select(JobApplications).where(
    #     JobApplications.user_id == user_identifier
    # )
    # job_app_count = await db_ops.count_query(query=job_app_query)

    context = {
        "page": "user",
        "user": user,
        "notes_count": notes_count,
        # "job_app_count": job_app_count,
        "message": message,
    }
    return templates.TemplateResponse(
        request=request, name="/users/user_info.html", context=context
    )


sso = GithubSSO(
    settings.github_client_id,
    settings.github_client_secret.get_secret_value(),
    f"{settings.github_call_back_domain}/users/callback",
)


@router.get("/github-login")
async def github_login():
    async with sso:
        return await sso.get_login_redirect()


@router.get("/callback")
async def github_callback(request: Request):
    async with sso:
        user = await sso.verify_and_process(request)

    user_stored = _safe_record(
        await db_ops.read_one_record(
            Select(Users).where(Users.user_name == user.display_name)
        )
    )

    if not user_stored:
        is_admin = False
        is_active = False
        if settings.admin_user.get_secret_value().lower() == user.display_name.lower():
            is_admin = True
            is_active = True
            add_roles = {}
            for role in RoleEnum:
                add_roles[role] = True
        else:
            add_roles = {"user_access": True}
        add_roles["mood_takeaway_months"] = DEFAULT_MOOD_TAKEAWAY_MONTHS
        new_user = Users(
            user_name=user.display_name,
            email=user.email,
            my_timezone=settings.default_timezone,
            is_active=is_active,
            is_admin=is_admin,
            roles=add_roles,
        )
        user_stored = _safe_record(await db_ops.create_one(new_user))
        logger.debug(user_stored)

    if user_stored is None:
        raise HTTPException(status_code=500, detail="Failed to create or load user")

    try:
        user_stored = user_stored.to_dict()
        roles = user_stored.get("roles") or {}
        if "mood_takeaway_months" not in roles:
            roles["mood_takeaway_months"] = DEFAULT_MOOD_TAKEAWAY_MONTHS
            await db_ops.update_one(
                table=Users,
                new_values={"roles": roles},
                record_id=user_stored["pkid"],
            )
            user_stored["roles"] = roles
        # Log the successful login attempt
        logger.info(f"Successful login attempt for user {user_stored}")
    except Exception as e:
        logger.error(f"Error: {e}")
        raise HTTPException(status_code=500, detail=f"An error occurred: {e}")

    # Set the user identifier in the session
    request.session["user_identifier"] = user_stored["pkid"]
    request.session["roles"] = user_stored["roles"]
    request.session["mood_takeaway_months"] = user_stored["roles"].get(
        "mood_takeaway_months", DEFAULT_MOOD_TAKEAWAY_MONTHS
    )
    request.session["is_active"] = user_stored["is_active"]
    if user_stored["is_admin"] is True:
        request.session["is_admin"] = True
    request.session["timezone"] = user_stored["my_timezone"]

    # Set the session expiration time
    session_duration = timedelta(minutes=settings.max_age)
    expiration_time = datetime.now() + session_duration
    request.session["exp"] = expiration_time.timestamp()

    # Create the response object

    # Update the last login date and reset the failed login attempts in the database
    login_update = await db_ops.update_one(
        table=Users,
        new_values={
            "date_last_login": datetime.utcnow(),
            "failed_login_attempts": 0,
        },
        record_id=user_stored["pkid"],
    )
    logger.debug(f"Login update: {login_update}")

    if user_stored["first_name"] is None or user_stored["last_name"] is None:
        response = RedirectResponse(
            url="/users/edit-user", status_code=status.HTTP_302_FOUND
        )
    else:
        # response.set_cookie(SESSION_COOKIE_NAME, access_token)
        response = RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)
    return response


# deactivate user endpoint

# delete user endpoint

# get user endpoint

# user metrics endpoint

# users metricts endpoint
