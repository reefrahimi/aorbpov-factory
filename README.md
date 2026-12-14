# Shorts Factory

Animated "choose what happens next" YouTube Shorts, rendered and posted automatically,
using free tools only: Python + cairo + ffmpeg to animate, Kokoro (open-source) for the
voiceover and character voices, the YouTube Data API to upload, and GitHub Actions to run it every day.

## How a series works

- Each series is one JSON file in `series/<channel>/`, with 3 to 5 parts.
- Every part except the finale ends on an **A/B choice card** ("Comment A or B").
- Part N+1 has two short **openings** (one for A, one for B) that both lead into the same
  **main** scenes. Each part costs only two extra scenes instead of doubling the story every time.
- The next day, the workflow counts the A/B comments on the last Short (one vote per
  commenter), renders the winning opening, uploads it, and thanks the top voter in the description.
- After the finale, the next series file in the folder starts on the following run.

## The channel plan

Run separate channels, each with its own characters, world and look. Never post the same
video, characters or captions on two channels, and never have them like or comment on each other.
Both YouTube and Meta treat that as coordinated inauthentic behaviour.

| Channel | Format | Status |
|---|---|---|
| `aorbpov` | "A or B POV": first-person survival dilemmas, a new cast and disaster each series. Series 1 stars Jade and Marco | Built: series 1 "The Raft" (4 parts) |
| `takethedealpov` | Money/temptation dilemmas ("a stranger offers you $X, but...") with an original cast | Needs its own sets and first series |
| `chooseyourquest` | Fantasy RPG adventure where the audience is the party's decision-maker | Needs its own sets and first series |

Adding a channel = a new folder in `series/`, drawing functions for its sets in
`render/render.py`, a refresh token secret, and its slot in the workflow.

## One-time setup (about 30 minutes)

1. **Channels:** in YouTube, create a channel for `aorbpov` (a brand channel under your
   Google account is fine). For audience, set "No, it's not made for kids". If a Short is
   marked made for kids, its comments switch off and the voting breaks.
2. **Google Cloud project** (free): console.cloud.google.com → new project → enable
   *YouTube Data API v3* → OAuth consent screen (External) → create an OAuth client ID of type
   *Desktop app* → download it as `client_secret.json`.
   - Set the consent screen's publishing status to **In production**. In *Testing*, refresh
     tokens expire after 7 days and the bot stops posting. You'll see an "unverified app" warning
     when you sign in; that's expected for your own private tool.
3. **Refresh token per channel**, on your own computer:
   `pip install google-auth-oauthlib && python post/get_refresh_token.py client_secret.json`
   Choose the right channel when Google asks.
4. **GitHub:** push this folder to a **public** repo (Actions minutes are free on public repos).
   Settings → Secrets → Actions: add `YT_CLIENT_ID`, `YT_CLIENT_SECRET`,
   `YT_REFRESH_TOKEN_AORBPOV`. Never commit `client_secret.json` or tokens.
5. **First test:** Actions → *Post Shorts* → Run workflow → channel `aorbpov`, privacy
   `private`. Check the result in YouTube Studio. If it's fine, delete it, reset
   `state/aorbpov.json` (just delete the file), and run it again as `public`. After that it runs daily.

### If uploads come out "Private (locked)"

Google's docs disagree on whether uploads from new, unverified API projects are forced to
private until the project passes a compliance audit. If your first test upload is locked,
apply for the audit (free; the form is in the YouTube API Services docs). Until then you can upload the
rendered files from the Actions run by hand.

## Limits worth knowing

- **Quota:** the default allows plenty for a few channels: one upload plus one vote count per channel per day.
- **Monetization:** YouTube won't pay out on "generic, repetitive or template-based" videos.
  Each series needs a genuinely new story, new sets and new jokes. Reusing one template with new
  words won't qualify for the Partner Program.

## Local commands

```
pip install -r requirements.txt          # plus ffmpeg and the Poppins font
# voice model: put kokoro-v1.0.onnx + voices-v1.0.bin in ~/kokoro (or set KOKORO_DIR)
python render/render.py series/aorbpov/01-the-raft.json --part 2 --branch B
python post/run.py --channel aorbpov --dry-run
```

## Writing scenes

Each scene in a series file looks like this:

```json
{"set": "river", "dist": 0.55, "shake": 0.4, "speaker": "jade",
 "say": "Okay. I've got the paddle. Everybody lean left!",
 "cast": {"jade": {"expr": "determined", "pose": "grip", "prop": "paddle"},
          "marco": {"expr": "worried", "pose": "stand"}}}
```

- `speaker`: `narrator`, `jade` or `marco`. Character lines get their own voice, a name tag and lip-sync.
- `expr`: calm, happy, worried, scared, shocked, determined, sleep
- `pose`: stand, sit, scared, grip, point, wave. `prop`: paddle, paddle_broken
- `sfx`: snap, splash.
- `mood`: calm, tense, panic, dramatic. Sets how fast the line is read and how long the pause after it is (panic = quick cuts, dramatic = a held beat).
- Pacing marks inside `say`: `...` = a trailing pause, `|` = a dramatic beat that isn't shown in the captions. Scenes last exactly as long as their line plus the mood's pause.
- Choice screens read the options aloud from `choice_lines` and light up each card as it's read.
- Sets: river (`dist` 0-1 = how close the edge is, `raft: false` = swimming), rock (`rope`), cave (`glow`), bank.
- Camera: everything is first person. `look` (-1 left ... 1 right) turns your head during a scene;
  the camera always sways and bobs with the water, harder as `dist` rises. `wake: true` opens on your eyes opening.
- `pov` at the top of a series file is the heading shown at the top of every story scene. It is not read aloud.

## Voices: free now, ElevenLabs later

By default every line is voiced by **Kokoro** (open-source, Apache 2.0 licence, fine for
monetized channels, costs nothing). To upgrade to ElevenLabs once the channels earn:

1. Subscribe to ElevenLabs **Starter or higher**. The free plan has no commercial licence and
   requires crediting ElevenLabs, so don't use it on channels you plan to monetize.
2. Pick a narrator, a voice for Jade and one for Marco; add them to *My Voices*.
3. Put their names in `voices.json` and add the API key as the GitHub secret `ELEVENLABS_API_KEY`.

Roles left blank in `voices.json` stay on Kokoro, and a failed ElevenLabs call falls back to
Kokoro for that line, so a run never fails because of the voice service. The default model is
`eleven_flash_v2_5` (cheapest per character); set `ELEVENLABS_MODEL` to change it.
