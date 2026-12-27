"""Build a detailed presentation for the current Face Access demo."""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt


ROOT = Path(__file__).resolve().parent
OUT = ROOT / "Face_Access_Project_Demo.pptx"

prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)

NAVY = RGBColor(11, 18, 32)
PANEL = RGBColor(20, 31, 50)
PANEL_DARK = RGBColor(5, 10, 20)
BLUE = RGBColor(59, 104, 239)
CYAN = RGBColor(52, 211, 199)
WHITE = RGBColor(244, 247, 252)
GREY = RGBColor(174, 188, 208)
GREEN = RGBColor(66, 214, 142)
RED = RGBColor(250, 105, 125)
ORANGE = RGBColor(255, 190, 85)
LINE = RGBColor(52, 68, 96)


def text(slide, x, y, w, h, value, size=17, color=WHITE, bold=False,
         font="Aptos", align=PP_ALIGN.LEFT):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(0.02)
    frame.margin_right = Inches(0.02)
    frame.margin_top = Inches(0.01)
    frame.margin_bottom = Inches(0.01)
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    paragraph = frame.paragraphs[0]
    paragraph.text = value
    paragraph.alignment = align
    paragraph.font.name = font
    paragraph.font.size = Pt(size)
    paragraph.font.bold = bold
    paragraph.font.color.rgb = color
    return box


def base_slide():
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = NAVY
    return slide


def title(slide, heading, subtitle=""):
    text(slide, 0.65, 0.28, 12.0, 0.55, heading, 27, WHITE, True)
    if subtitle:
        text(slide, 0.68, 0.84, 11.9, 0.36, subtitle, 12, GREY)
    rule = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Inches(0.68), Inches(1.25), Inches(11.95), Inches(0.025)
    )
    rule.fill.solid()
    rule.fill.fore_color.rgb = BLUE
    rule.line.fill.background()


def footer(slide):
    number = len(prs.slides)
    text(slide, 12.0, 7.08, 0.55, 0.2, f"{number:02d}", 9, GREY,
         align=PP_ALIGN.RIGHT)
    text(slide, 0.7, 7.04, 8.0, 0.22, "FACE ACCESS  |  PROJECT PRESENTATION", 8, GREY)


def note(slide, cue):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.7), Inches(6.48),
        Inches(11.9), Inches(0.42)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = PANEL_DARK
    shape.line.color.rgb = LINE
    text(slide, 0.88, 6.5, 11.52, 0.37, "PRESENTER CUE  " + cue, 10, CYAN)


def card(slide, x, y, w, h, heading, body, accent=BLUE, body_size=13):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = PANEL
    shape.line.color.rgb = accent
    shape.line.width = Pt(1.25)
    if h < 0.9:
        if body:
            text(slide, x + 0.14, y + 0.04, w - 0.28, 0.27, heading, 11, accent, True)
            text(slide, x + 0.14, y + 0.31, w - 0.28, h - 0.34, body, 10, WHITE)
        else:
            text(slide, x + 0.14, y + 0.04, w - 0.28, h - 0.08, heading, 12, accent, True)
    else:
        text(slide, x + 0.18, y + 0.12, w - 0.36, 0.38, heading, 15, accent, True)
        text(slide, x + 0.18, y + 0.57, w - 0.36, h - 0.68, body, body_size, WHITE)
    return shape


def bullets(slide, x, y, w, h, items, size=16, color=WHITE):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = True
    frame.margin_left = Inches(0.08)
    frame.margin_right = Inches(0.05)
    frame.margin_top = Inches(0.03)
    for index, item in enumerate(items):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = item
        paragraph.level = 0
        paragraph.font.name = "Aptos"
        paragraph.font.size = Pt(size)
        paragraph.font.color.rgb = color
        paragraph.space_after = Pt(9)
    return box


def code(slide, x, y, w, h, heading, snippet, font_size=11):
    text(slide, x, y, w, 0.34, heading, 12, CYAN, True)
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE, Inches(x), Inches(y + 0.38),
        Inches(w), Inches(h - 0.38)
    )
    shape.fill.solid()
    shape.fill.fore_color.rgb = PANEL_DARK
    shape.line.color.rgb = LINE
    box = slide.shapes.add_textbox(
        Inches(x + 0.16), Inches(y + 0.48), Inches(w - 0.3), Inches(h - 0.54)
    )
    frame = box.text_frame
    frame.clear()
    frame.word_wrap = False
    for index, line in enumerate(snippet.strip("\n").splitlines()):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = line
        paragraph.font.name = "Consolas"
        paragraph.font.size = Pt(font_size)
        paragraph.font.color.rgb = GREY


def flow_step(slide, x, y, w, label, detail, accent=BLUE):
    card(slide, x, y, w, 1.28, label, detail, accent, 11)


# 1 — cover
slide = base_slide()
text(slide, 0.88, 1.05, 11.4, 0.42, "COMPUTER VISION  •  PYTHON  •  ACCESS CONTROL", 13, CYAN, True)
text(slide, 0.85, 1.72, 11.5, 1.1, "Face Access", 46, WHITE, True)
text(slide, 0.9, 2.85, 11.2, 0.6,
     "Problem statement, solution, code walkthrough & live demo", 22, GREY)
card(slide, 0.9, 4.25, 5.2, 1.35, "PROJECT QUESTION",
     "How can a camera distinguish enrolled employees from unknown visitors without trusting one frame?", CYAN, 15)
card(slide, 6.5, 4.25, 5.6, 1.35, "SCOPE",
     "A local prototype with face matching, basic liveness, event history, email alerts and a simulated door.", BLUE, 15)
text(slide, 0.9, 6.18, 11.4, 0.38, "Prepared presentation • Includes presenter cues on each slide", 12, GREY)
footer(slide)

# 2 — problem
slide = base_slide()
title(slide, "01  |  Problem statement / Problématique",
      "The challenge is not simply detecting a face; it is making a careful access decision.")
card(slide, 0.75, 1.6, 3.75, 3.65, "IDENTITY UNCERTAINTY",
     "Lighting, pose, distance and camera quality can change how a face appears. A weak match can confuse an employee with an unknown person.", BLUE, 15)
card(slide, 4.8, 1.6, 3.75, 3.65, "SPOOFING RISK",
     "A still photo can resemble a registered employee. A single image cannot prove that a live person is standing at the camera.", ORANGE, 15)
card(slide, 8.85, 1.6, 3.75, 3.65, "OPERATIONS",
     "An access system also needs an understandable dashboard, an audit trail, privacy controls and a way to know if email delivery failed.", CYAN, 15)
text(slide, 1.0, 5.55, 11.2, 0.62,
     "PROBLÉMATIQUE: How to reduce false decisions while keeping the system usable and transparent?",
     18, WHITE, True, align=PP_ALIGN.CENTER)
note(slide, "Explain that this is a prototype: its aim is to demonstrate safer decision flow, not promise perfect recognition.")
footer(slide)

# 3 — goals and scope
slide = base_slide()
title(slide, "02  |  Proposed solution / Solution proposée",
      "Combine several kinds of evidence, then make the result visible.")
bullets(slide, 0.95, 1.55, 6.1, 4.55, [
    "Detect a face and compare it with enrolled employee templates.",
    "Collect votes across several consecutive camera frames.",
    "For an employee, require the configured blink and head movement checks.",
    "Only classify a stranger as confirmed unknown after repeated confident unknown matches.",
    "Log the decision, keep temporary evidence and queue an email alert.",
], 16)
card(slide, 7.55, 1.75, 4.65, 1.35, "ACCESS GRANTED",
     "Consistent employee match + liveness evidence", GREEN, 14)
card(slide, 7.55, 3.35, 4.65, 1.35, "CONFIRMED UNKNOWN",
     "Door remains locked + event, temporary snapshot and email attempt", RED, 14)
card(slide, 7.55, 4.95, 4.65, 1.0, "UNCERTAIN",
     "Retry or review; do not treat uncertainty as proof of a stranger.", ORANGE, 13)
note(slide, "Describe uncertainty as a deliberate third result, not a forced yes/no.")
footer(slide)

# 4 — architecture
slide = base_slide()
title(slide, "03  |  System architecture",
      "One Python process coordinates the desktop camera and the local web dashboard.")
flow_step(slide, 0.7, 1.75, 1.85, "WEBCAM", "OpenCV reads frames")
flow_step(slide, 2.85, 1.75, 1.95, "DETECT", "YuNet locates face(s)", CYAN)
flow_step(slide, 5.1, 1.75, 1.95, "RECOGNIZE", "SFace compares features", BLUE)
flow_step(slide, 7.35, 1.75, 1.95, "DECIDE", "Votes + liveness", ORANGE)
flow_step(slide, 9.6, 1.75, 2.65, "RESPOND", "Door state, logs, alerts", GREEN)
card(slide, 1.1, 3.65, 4.8, 1.55, "DESKTOP UI",
     "Tkinter preview, employee registration, login details, email setup and status.", BLUE, 14)
card(slide, 7.15, 3.65, 4.8, 1.55, "LOCAL WEB UI",
     "FastAPI dashboard, live camera view, camera-photo enrollment, recent activity and simulated door status.", CYAN, 14)
text(slide, 1.05, 5.65, 11.3, 0.38,
     "Dashboard binds to 127.0.0.1: local to this PC; it is not publicly deployed.", 15, ORANGE, True)
note(slide, "Point out that the dashboard is served locally by the app; the lock shown is simulated.")
footer(slide)

# 5 — technologies
slide = base_slide()
title(slide, "04  |  Technologies and responsibilities",
      "The project is separated into modules so the camera, decisions and storage are easier to explain.")
modules = [
    ("Python + OpenCV", "Camera frames, image processing, YuNet/SFace"),
    ("Tkinter", "Desktop camera interface"),
    ("FastAPI + Uvicorn", "Local authenticated dashboard and API"),
    ("SQLite", "Employee identities and event history"),
    ("NumPy", "128-value face feature arrays"),
    ("SMTP + SQLite outbox", "Text alerts and retry after temporary mail failures"),
]
for index, (name, role) in enumerate(modules):
    x = 0.8 + (index % 3) * 4.15
    y = 1.6 + (index // 3) * 2.05
    card(slide, x, y, 3.75, 1.55, name, role, BLUE if index % 2 == 0 else CYAN, 13)
note(slide, "Mention that dependencies are installed in the project's isolated .venv environment.")
footer(slide)

# 6 — project map
slide = base_slide()
title(slide, "05  |  Code map: where to find each feature",
      "Start with the entry point, follow the decision path, then inspect persistence and user interfaces.")
files = [
    ("app.py", "Starts Tkinter, camera worker and local dashboard."),
    ("access_system.py", "Registration, votes, liveness gate, grant/deny decision."),
    ("face_engine.py", "Face detection and LBPH/SFace recognition."),
    ("liveness.py", "Eye/blink and head-movement trackers."),
    ("storage.py", "SQLite, CSV, face templates and alert snapshots."),
    ("web_app.py", "Dashboard HTML, camera-photo enrollment API and validation."),
    ("email_alerts.py", "SMTP test, text alerts and persistent retry outbox."),
    ("door.py / config.py", "Simulated lock + settings and decision thresholds."),
]
for index, (name, role) in enumerate(files):
    y = 1.5 + index * 0.56
    text(slide, 0.95, y, 2.55, 0.35, name, 14, CYAN, True, font="Consolas")
    text(slide, 3.55, y, 8.6, 0.35, role, 14, WHITE)
note(slide, "Use this slide as your source-code navigation map when your teacher asks where a feature lives.")
footer(slide)

# 7 — recognition
slide = base_slide()
title(slide, "06  |  Face detection vs face recognition",
      "Two separate tasks: find a face first, then compare it with enrolled identities.")
card(slide, 0.85, 1.55, 3.7, 3.5, "1. DETECTION — YuNet",
     "The detector locates face boxes and landmarks in each camera frame. It answers: “Where is a face?”", CYAN, 16)
card(slide, 4.85, 1.55, 3.7, 3.5, "2. ALIGNMENT — SFace",
     "The recognizer aligns the detected face and converts it into a 128-number feature vector.", BLUE, 16)
card(slide, 8.85, 1.55, 3.7, 3.5, "3. COMPARISON",
     "The app compares a live vector with stored employee vectors using cosine similarity. Higher similarity means a closer match.", GREEN, 15)
code(slide, 1.05, 5.22, 7.2, 1.05, "RECOGNITION THRESHOLDS  |  config.py",
     "SFACE_THRESHOLD = 0.363          # minimum employee match\nSFACE_STRANGER_THRESHOLD = 0.25    # confident-unknown boundary", 10)
card(slide, 8.65, 5.22, 3.55, 1.05, "IMPORTANT",
     "A score is evidence—not certainty.", ORANGE, 12)
note(slide, "Clarify that the app does not search the internet; employee templates and matching run locally.")
footer(slide)

# 8 — decision logic
slide = base_slide()
title(slide, "07  |  Decision logic: several frames, not one guess",
      "The actual default thresholds are configured in config.py.")
code(slide, 0.8, 1.55, 6.15, 4.35, "VOTE WINDOW  |  access_system.py + config.py",
     "DECISION_WINDOW = 7\nGRANT_MIN_VOTES = 5\nDENY_MIN_VOTES = 6\n\ncounts = Counter(v for v, _, _ in self.votes)\ntop, top_n = counts.most_common(1)[0]\n\nif top != UNKNOWN and top_n >= GRANT_MIN_VOTES:\n    # next: require liveness\n    ...\nelif counts.get(UNKNOWN, 0) >= DENY_MIN_VOTES:\n    # next: confirm unknown confidence\n    ...", 11)
card(slide, 7.35, 1.65, 4.85, 1.15, "EMPLOYEE",
     "At least 5 matching votes in the 7-frame window; liveness must also pass.", GREEN, 14)
card(slide, 7.35, 3.05, 4.85, 1.15, "UNKNOWN",
     "At least 6 unknown votes, and the unknown-confidence check must pass.", RED, 14)
card(slide, 7.35, 4.45, 4.85, 1.15, "UNCERTAIN",
     "No false certainty: wait, ask for a better view, or record a review result.", ORANGE, 14)
note(slide, "Explain that 5/7 and 6/7 reduce the effect of one bad frame; they do not mathematically guarantee accuracy.")
footer(slide)

# 9 — liveness
slide = base_slide()
title(slide, "08  |  Liveness: blink + movement",
      "A face match alone is not enough to grant access.")
card(slide, 0.8, 1.65, 3.75, 2.45, "BLINK TRACKER",
     "Looks for open eyes, a brief closed-eye interval, then open eyes again. Configuration: at least 2 open frames before closure; no more than 6 closed frames.", CYAN, 14)
card(slide, 4.8, 1.65, 3.75, 2.45, "HEAD MOVEMENT",
     "Tracks face-box center movement. The default required movement is 18 pixels, measured from the initial face position.", BLUE, 14)
card(slide, 8.8, 1.65, 3.75, 2.45, "TIME LIMIT",
     "A recognized person has up to 6 seconds to satisfy liveness. If they do not, access stays locked and the event is a review—not a confirmed unknown alert.", ORANGE, 14)
code(slide, 1.05, 4.45, 6.7, 1.45, "CORE GATE  |  access_system.py",
     "blink_ok = self.blinks.blinked_since(since)\nmovement_ok = self.head_movement.movement_since(since)\nreturn blink_ok and movement_ok", 11)
card(slide, 8.0, 4.45, 4.4, 1.45, "LIMIT",
     "This basic check can be fooled by video replay. It is not certified anti-spoofing.", RED, 14)
note(slide, "Say clearly: a still image should fail the blink test, but this simple liveness logic cannot defeat every attack.")
footer(slide)

# 10 — core code walkthrough
slide = base_slide()
title(slide, "09  |  Code walkthrough: frame to decision",
      "The access-system class is the application’s decision-making core.")
code(slide, 0.8, 1.5, 7.2, 4.55, "SIMPLIFIED FROM access_system.py",
     "faces = self.engine.recognize(frame)\nmain = faces[0]                 # largest detected face\nself.votes.append((vote, now, main))\n\ncounts = Counter(v for v, _, _ in self.votes)\ntop, top_n = counts.most_common(1)[0]\n\nif employee_votes_are_enough:\n    if self._is_live(now):\n        decision = self._grant(main, now)\n    else:\n        wait_for_blink_or_review()\nelif confident_unknown_votes_are_enough:\n    decision = self._deny(frame, main, now,\n                          confirmed_unknown=True)", 10)
card(slide, 8.4, 1.7, 3.85, 1.2, "ENGINE",
     "Returns face identity, score and confidence.", BLUE, 13)
card(slide, 8.4, 3.15, 3.85, 1.2, "VOTING",
     "Recent results are kept in a bounded deque.", CYAN, 13)
card(slide, 8.4, 4.6, 3.85, 1.2, "SIDE EFFECTS",
     "Grant opens simulated door; denial logs and can queue email.", GREEN, 13)
note(slide, "Walk from top to bottom: recognize, vote, gate, then perform side effects.")
footer(slide)

# 11 — concurrency
slide = base_slide()
title(slide, "10  |  App structure: keeping the camera responsive",
      "The project separates slow camera work from the graphical interface.")
card(slide, 0.85, 1.6, 3.7, 2.0, "CAMERA WORKER THREAD",
     "Reads frames, runs recognition and consumes registration commands. It publishes the latest frame for the dashboard.", BLUE, 14)
card(slide, 4.85, 1.6, 3.7, 2.0, "TKINTER MAIN LOOP",
     "Drains the worker queue, updates the desktop preview and refreshes access logs/status.", CYAN, 14)
card(slide, 8.85, 1.6, 3.7, 2.0, "WEB SERVER THREAD",
     "Uvicorn serves the authenticated dashboard on 127.0.0.1 while the desktop app stays running.", GREEN, 14)
code(slide, 1.05, 4.15, 6.4, 1.5, "WHY USE A QUEUE?",
     "worker.commands.put((\"register_images\", name, images, result))\n# camera worker owns the face engine\n# UI/API wait for the registration result", 11)
card(slide, 7.85, 4.15, 4.35, 1.5, "DESIGN BENEFIT",
     "One thread controls the recognizer, while the UI and web requests avoid competing to modify it.", ORANGE, 14)
note(slide, "Explain this as a reliability choice: the interface should not freeze while frames are processed.")
footer(slide)

# 12 — enrollment
slide = base_slide()
title(slide, "11  |  Employee enrollment from the dashboard camera",
      "The current dashboard captures still photos from the live entrance-camera stream.")
flow_step(slide, 0.8, 1.55, 2.25, "1. ENTER NAME", "Employee gives consent", BLUE)
flow_step(slide, 3.35, 1.55, 2.25, "2. CAPTURE", "Take 1–8 camera photos", CYAN)
flow_step(slide, 5.9, 1.55, 2.25, "3. VALIDATE", "One face per photo", ORANGE)
flow_step(slide, 8.45, 1.55, 2.25, "4. EMBED", "SFace creates features", BLUE)
flow_step(slide, 11.0, 1.55, 1.55, "5. SAVE", "Templates", GREEN)
code(slide, 0.9, 3.35, 6.45, 2.4, "DATA PATH  |  web_app.py → access_system.py → storage.py",
     "canvas.drawImage(liveCamera, ...)\nimage = canvas.toDataURL(\"image/jpeg\")\nPOST /api/employees {name, images, consent}\n\n# server checks consent, size, format and face count\n# SFace stores vectors; not the source photo", 11)
card(slide, 7.8, 3.55, 4.45, 1.8, "PRIVACY DETAIL",
     "Enrollment images travel to the local app for processing. SFace stores 128-number templates; these are still sensitive biometric data.", ORANGE, 14)
note(slide, "Show the button under Entrance camera, capture a sample and point out Undo last. Do not promise zero privacy risk.")
footer(slide)

# 13 — storage
slide = base_slide()
title(slide, "12  |  What is saved, and for how long?",
      "Local files make the demo simple, but the data still deserves protection.")
items = [
    ("Employee identity", "SQLite employees table"),
    ("Face templates", "data/employees/<id>_<name>/sface_features.npy"),
    ("Events", "SQLite data/access.db and data/access_log.csv"),
    ("Unknown snapshots", "data/alerts/; automatically expire after 5 minutes"),
    ("Pending email", "data/email_outbox.sqlite3; retry state"),
]
for index, (label, location) in enumerate(items):
    y = 1.52 + index * 0.78
    card(slide, 0.85, y, 3.05, 0.62, label, "", BLUE, 12)
    text(slide, 4.15, y, 7.95, 0.58, location, 14, WHITE)
card(slide, 0.9, 5.65, 5.35, 0.72, "NOT ENCRYPTED AT REST",
     "Protect the PC and restrict access to the data folder.", RED, 12)
card(slide, 6.85, 5.65, 5.35, 0.72, "EMAIL IS TEXT ONLY",
     "Alert email does not include the face snapshot.", CYAN, 12)
note(slide, "Distinguish a face template from a normal photo: it is not a viewable image, but remains biometric data.")
footer(slide)

# 14 — email
slide = base_slide()
title(slide, "13  |  Email alert workflow",
      "Email is enabled only after a real test message succeeds.")
flow_step(slide, 0.9, 1.6, 2.35, "UNKNOWN CONFIRMED", "6 confident votes", RED)
flow_step(slide, 3.55, 1.6, 2.35, "QUEUE EVENT", "Persist for retry", ORANGE)
flow_step(slide, 6.2, 1.6, 2.35, "SMTP SEND", "TLS / Gmail", BLUE)
flow_step(slide, 8.85, 1.6, 3.25, "VISIBLE STATUS", "Dashboard reports result/error", GREEN)
bullets(slide, 1.0, 3.45, 6.0, 2.4, [
    "Configure / test email validates the 16-letter Gmail App Password.",
    "Port 587 is tried first; Gmail SSL port 465 is a fallback.",
    "If alert delivery fails, the outbox retains it and retries later.",
    "Uncertain matches and failed liveness do not send unknown-person alerts.",
], 14)
code(slide, 7.4, 3.45, 4.75, 2.1, "EMAIL PRIVACY",
     "Subject: Access alert\nBody: time, reason, score\nAttachment: none", 12)
note(slide, "Demonstrate the test-email button separately from the unknown-person alert. A test proves current SMTP access only.")
footer(slide)

# 15 — run & demo
slide = base_slide()
title(slide, "14  |  How to run and present the live demo",
      "Use the existing project environment; keep the desktop application open.")
code(slide, 0.85, 1.5, 6.1, 3.6, "WINDOWS START",
     "# In the face_access folder\n.\\.venv\\Scripts\\python.exe app.py\n\n# Or double-click start_demo.bat\n# Browser on this PC: open dashboard\n# Username/password: Show login details", 12)
bullets(slide, 7.45, 1.65, 4.75, 3.5, [
    "1. Open the dashboard and show the live camera.",
    "2. Add a consenting demo employee from that camera.",
    "3. Stand in view, blink and move your head slightly.",
    "4. Show the granted event and simulated door state.",
    "5. For email, first use Configure / test email.",
], 15)
card(slide, 1.0, 5.55, 11.15, 0.72, "IMPORTANT",
     "The dashboard is local to this PC; there is no mobile/public URL. The door is simulated.", ORANGE, 13)
note(slide, "Keep a registered face and good lighting ready before the audience arrives; do not rely on a live email demo without a successful test.")
footer(slide)

# 16 — presenter script
slide = base_slide()
title(slide, "15  |  Suggested 5–7 minute oral presentation",
      "A short script you can adapt. Speak naturally; do not read every code line.")
script = [
    ("OPEN — 30 sec", "“My project is a face-access prototype. The problem is how to recognize an employee while avoiding a decision from one unreliable frame.”"),
    ("SOLUTION — 60 sec", "“It combines face detection, SFace comparison, multiple-frame voting and basic blink/head-movement checks.”"),
    ("CODE — 2 min", "“app.py starts the camera and interfaces. face_engine.py finds and compares faces. access_system.py votes and decides. storage.py logs; email_alerts.py sends/retries.”"),
    ("DEMO — 2 min", "“I will add a consenting employee from the live feed, then show a recognition attempt and the dashboard event. The door shown is simulated.”"),
    ("LIMITS — 45 sec", "“This is not perfect identity verification: lighting can affect results, basic liveness can be spoofed, and biometric templates are sensitive.”"),
    ("CLOSE — 20 sec", "“The project demonstrates a full software flow and shows where stronger anti-spoofing and real hardware would fit.”"),
]
for index, (label, line) in enumerate(script):
    y = 1.48 + index * 0.77
    text(slide, 0.95, y, 2.15, 0.45, label, 13, CYAN, True)
    text(slide, 3.0, y, 9.1, 0.62, line, 13, WHITE)
note(slide, "This slide can be used as your rehearsal notes. Aim for 5–7 minutes and pause during the live demo.")
footer(slide)

# 17 — tests
slide = base_slide()
title(slide, "16  |  Testing and verification",
      "Automated tests validate decision logic, API behavior and email failure handling.")
card(slide, 0.85, 1.6, 3.75, 2.2, "ACCESS LOGIC",
     "Known grant, unknown denial, uncertain result, votes, cooldown and liveness edge cases.", GREEN, 14)
card(slide, 4.8, 1.6, 3.75, 2.2, "DASHBOARD",
     "Authentication, employee enrollment validation, upload limits, camera status and same-origin action rules.", BLUE, 14)
card(slide, 8.75, 1.6, 3.75, 2.2, "EMAIL",
     "App-password validation, SMTP fallback, visible errors, outbox retry and text-only messages.", CYAN, 14)
code(slide, 1.0, 4.35, 7.0, 1.3, "RUN TESTS IN POWERSHELL",
     ".\\.venv\\Scripts\\python.exe -m unittest discover tests -v", 12)
card(slide, 8.45, 4.35, 3.95, 1.3, "LATEST CHECK",
     "55 tests passed in this workspace.", GREEN, 14)
note(slide, "Explain tests are repeatable checks—not proof that every camera, network or real-world face will work.")
footer(slide)

# 18 — limitations
slide = base_slide()
title(slide, "17  |  Limitations and responsible next steps",
      "A student prototype should be presented honestly and used safely.")
card(slide, 0.85, 1.55, 3.75, 3.85, "CURRENT LIMITS",
     "• Recognition can make mistakes.\n• Basic blink checks can be fooled by replay video.\n• Templates are not encrypted at rest.\n• Dashboard runs only on this PC.\n• Door hardware is not connected.", RED, 15)
card(slide, 4.8, 1.55, 3.75, 3.85, "NEXT ENGINEERING STEPS",
     "• Evaluate false acceptance/rejection with consented data.\n• Add stronger anti-spoofing/depth sensing.\n• Encrypt and restrict biometric data.\n• Add operational monitoring and backups.", CYAN, 15)
card(slide, 8.75, 1.55, 3.75, 3.85, "REAL DEPLOYMENT",
     "Requires a security review, privacy/legal assessment, safe hardware integration, emergency fallback and human oversight.", ORANGE, 15)
note(slide, "Do not describe the app as 100% accurate or production-ready. The prototype is a learning demonstration.")
footer(slide)

# 19 — Q&A
slide = base_slide()
text(slide, 0.95, 1.15, 11.2, 0.6, "CONCLUSION", 14, CYAN, True)
text(slide, 0.9, 1.85, 11.5, 1.0, "From a camera frame to an auditable decision", 34, WHITE, True)
text(slide, 1.0, 3.15, 10.9, 0.85,
     "Detection → recognition → liveness → voting → decision → logging / alert",
     19, GREY, align=PP_ALIGN.CENTER)
card(slide, 1.1, 4.6, 4.8, 1.1, "KEY TAKEAWAY",
     "Several checks are better than trusting one face score.", GREEN, 15)
card(slide, 7.0, 4.6, 4.8, 1.1, "QUESTIONS",
     "Thank you. I’m ready to explain the code or demo.", BLUE, 15)
footer(slide)

prs.save(OUT)
print(OUT)
