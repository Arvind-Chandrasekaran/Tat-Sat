from getpass import getpass
from pathlib import Path

from dotenv import dotenv_values
from supabase import create_client

env = dotenv_values(Path(__file__).with_name(".env"))
supabase = create_client(env["SUPABASE_PROJECT_URL"], env["SUPABASE_PUBLISHABLE_KEY"])

email = input("Email: ").strip()
password = getpass("Password: ")
username = input("Username (leave empty to test without one): ").strip()

credentials = {"email": email, "password": password}
if username:
    # This becomes raw_user_meta_data, which the trigger function reads
    credentials["options"] = {"data": {"username": username}}

try:
    response = supabase.auth.sign_up(credentials)
    print("Signup worked. User ID:", response.user.id)
except Exception as error:
    print("Signup failed:", type(error).__name__, "-", error)