"""Run once per channel on your own computer to get its refresh token.

  pip install google-auth-oauthlib
  python post/get_refresh_token.py client_secret.json

A browser opens: sign in, pick the channel (brand account) this token is for, allow access.
Copy the printed refresh token into a GitHub secret named YT_REFRESH_TOKEN_<CHANNEL>.
Never commit client_secret.json or the token to the repo.
"""
import sys
from google_auth_oauthlib.flow import InstalledAppFlow

SCOPES = ["https://www.googleapis.com/auth/youtube.upload",
          "https://www.googleapis.com/auth/youtube.force-ssl"]  # force-ssl = read comments

flow = InstalledAppFlow.from_client_secrets_file(sys.argv[1], SCOPES)
creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
print("\nREFRESH TOKEN (store it as a GitHub secret):\n")
print(creds.refresh_token)
