"""Help & Support content: categories, FAQs and step-by-step guides.

Every answer describes what WoundScan AI really does today (checked against the app). If a feature changes, change the
answer here; do not describe features that are not built. Content is in English only: the interface has no
translations yet (models.UI_LANGUAGES), while the WoundScan AI assistant can answer in English, Tamil, Telugu and Kannada.

Answer format: a list of paragraphs; a paragraph that starts with "- " is shown as a bullet.
"go" is (endpoint, label, url fragment) for the related panel.
"""

CATEGORIES = [
    dict(key="start", title="Getting Started", icon="sparkles", go=("portal.home", "Open My Dashboard", ""),
         blurb="Your account, the dashboard and finding your way around.",
         topics=["Creating and managing an account", "Understanding the dashboard", "Updating profile information",
                 "Navigating WoundScan AI"]),
    dict(key="wounds", title="My Wounds", icon="bandage", go=("portal.wounds", "Open My Wounds", ""),
         blurb="Adding wounds and keeping each one's records apart.",
         topics=["Adding a new wound", "Managing multiple wound records", "Understanding wound IDs",
                 "Updating wound information"]),
    dict(key="upload", title="Upload Wound Photo", icon="camera", go=("portal.upload", "Upload a photo", ""),
         blurb="Taking good photos, the four-step check-in and what the analysis means.",
         topics=["Uploading wound photographs", "Choosing suitable photographs", "Understanding image quality",
                 "Photograph date versus upload date", "Understanding AI analysis results",
                 "Understanding measurement limitations"]),
    dict(key="progress", title="Healing Progress", icon="chart", go=("portal.timeline", "Open Healing Progress", ""),
         blurb="Reading the graph, measurement points and photo comparisons.",
         topics=["Understanding the healing graph", "Understanding measurement points",
                 "Why some photographs are not plotted", "Understanding missing measurements",
                 "Comparing wound photographs", "Understanding measurement calibration"]),
    dict(key="treatment", title="Treatment Tracker", icon="pill", go=("portal.treatments", "Open Treatment Tracker", ""),
         blurb="Treatments, medicines and dressing changes you record.",
         topics=["Creating treatment records", "Managing medication information", "Recording dressing changes",
                 "Understanding treatment history"]),
    dict(key="journal", title="Daily Wound Journal", icon="book", go=("portal.journal", "Open the journal", ""),
         blurb="Daily check-ins, pain, symptoms, photos and voice.",
         topics=["Creating daily check-ins", "Recording pain and symptoms", "Adding wound photographs",
                 "Using voice input where supported"]),
    dict(key="reminders", title="Care Reminders", icon="alarm", go=("portal.reminders", "Open Care Reminders", ""),
         blurb="Schedules, snoozing, completing activities and alerts.",
         topics=["Creating reminders", "Recurring reminders", "Snoozing and rescheduling", "Marking activities complete",
                 "Understanding the Care Consistency Tracker", "Managing notifications"]),
    dict(key="reports", title="Medical Reports", icon="report", go=("portal.reports", "Open Medical Reports", ""),
         blurb="Generating, downloading and reading your reports.",
         topics=["Generating reports", "Downloading reports", "Understanding report sections"]),
    dict(key="assistant", title="AI Chatbot", icon="sparkle-hand", go=("portal.assistant", "Open the assistant", ""),
         blurb="Asking WoundScan AI questions, languages, voice and limits.",
         topics=["Asking questions", "Supported languages", "Voice input", "Listening to chatbot responses",
                 "Understanding AI limitations"]),
    dict(key="settings", title="Settings & Privacy", icon="settings", go=("portal.settings", "Open Settings", ""),
         blurb="Themes, comfort, languages, notifications, security and your data.",
         topics=["Changing themes", "Dark Mode", "Language preferences", "Smart Comfort Mode",
                 "Notification preferences", "Account security", "Data privacy"]),
]

FAQS = [
    # ------------------------------------------------------------------ getting started
    dict(id="account-create", cat="start", popular=True, q="How do I create an account and sign in?",
         a=["On the sign-in page choose Register and enter your name, e-mail address and a password of at least 8 "
            "characters, or use Sign in with Google if it is shown.",
            "After you register you are taken to a short set-up where you add your first wound.",
            "If you registered with e-mail and later use Google with the same e-mail address, both ways open the same "
            "account."],
         go=("portal.profile", "My Profile", "")),
    dict(id="dashboard", cat="start", q="What does My Dashboard show?",
         a=["My Dashboard is your home page. It shows the wound you have selected: your latest photo result, your "
            "healing progress from measured photos, when your next weekly photo is due, your treatments and your "
            "recent activity.",
            "If you have more than one wound, switch between them with the wound selector at the top of the page."],
         go=("portal.home", "My Dashboard", "")),
    dict(id="profile", cat="start", q="How do I update my profile information?",
         a=["Open My Profile in the sidebar. You can change your name, date of birth, sex and whether you have "
            "diabetes, then save.",
            "Your sign-in e-mail address is shown in Settings > Account. Your password can be changed there too "
            "(unless you only sign in with Google, where Google manages your password)."],
         go=("portal.profile", "My Profile", "")),
    dict(id="navigate", cat="start", q="How do I find my way around WoundScan AI?",
         a=["The sidebar on the left groups everything: Main (dashboard, profile, wounds, photo upload, Healing "
            "Progress), Wound care (Treatment Tracker, Daily Wound Journal, Medical Reports, Care Reminders) and "
            "Account (Settings, Notifications, Help & Support, Sign Out).",
            "On a phone, open the sidebar with the menu button at the top. The round WoundScan AI button at the "
            "bottom right opens the assistant on any page."]),
    # ------------------------------------------------------------------ wounds
    dict(id="wound-add", cat="wounds", popular=True, q="How do I add a new wound?",
         a=["Open My Wounds and choose Add wound, enter where the wound is (for example 'Left heel'), and optionally "
            "its type and the date it started.",
            "You can also add a wound from My Profile. Your very first wound is added together with your first photo."],
         go=("portal.wounds", "My Wounds", "")),
    dict(id="wound-multiple", cat="wounds", q="Can I track more than one wound?",
         a=["Yes. Each wound has its own photos, measurements, Healing Progress graph, journal entries, treatments and "
            "reports. Photos of one wound are never compared with photos of another.",
            "When you upload a photo, check that the right wound is selected at the top of the upload page."],
         go=("portal.wounds", "My Wounds", "")),
    dict(id="wound-id", cat="wounds", q="What is a wound ID like W-0004?",
         a=["Every wound gets a short code, such as W-0004. It appears in My Wounds and on your medical reports so "
            "you and your care team can tell wounds apart, even if two have similar names."]),
    dict(id="wound-update", cat="wounds", q="How do I mark a wound as healed or remove it?",
         a=["Open the wound's details from My Wounds. There you can change its status between active and healed.",
            "You can also delete a wound there. Deleting removes that wound and all of its photos, so you are asked "
            "to confirm first."],
         go=("portal.wounds", "My Wounds", "")),
    # ------------------------------------------------------------------ upload
    dict(id="upload-how", cat="upload", popular=True, q="How do I upload a wound photo?",
         a=["Open Upload Wound Photo. The check-in has four steps: Choose photo, Mark wound, Calibrate and Analyse.",
            "- Choose or take the photo.",
            "- Mark the wound if asked, so the analysis looks at the right area.",
            "- Calibrate: confirm the ruler or calibration sticker in the photo so the size can be measured in cm².",
            "- Analyse: WoundScan AI finds the wound outline, measures it and estimates tissue colours.",
            "You can also note symptoms with the photo."],
         go=("portal.upload", "Upload Wound Photo", "")),
    dict(id="upload-good-photo", cat="upload", popular=True, q="What makes a good wound photo?",
         a=["Follow the photo checklist on the upload page:",
            "- Place a ruler or the calibration sticker beside the wound, on the same level as the skin.",
            "- Hold the camera straight above the wound, not at an angle.",
            "- Use even light without flash, and avoid shadows.",
            "- Keep the same distance and position each time, so photos are easier to compare."],
         go=("portal.upload", "Upload Wound Photo", "")),
    dict(id="upload-quality", cat="upload", q="What does the image quality check mean?",
         a=["After the analysis, the photo's page shows how usable the photo was, for example if it was blurred, too "
            "dark or taken at an angle. A low-quality photo can still be saved, but its measurement may be less "
            "reliable. Retaking the photo with better light usually helps."]),
    dict(id="upload-dates", cat="upload", q="What is the difference between the photo date and the upload date?",
         a=["The photo date is when the photo was taken; the upload date is when you added it. Healing Progress orders "
            "photos by the date they were taken.",
            "If you upload an older photo, set the correct date and time during upload, or change it later on the "
            "photo's page. Changing the date moves the photo in your history but does not change its measurements."]),
    dict(id="upload-ai", cat="upload", q="What do the AI analysis results mean?",
         a=["Each photo gets an automatic analysis: the wound outline, the area (when a scale is confirmed) and an "
            "estimate of tissue colours (for example red, yellow, dark and pink).",
            "If AI image review is available, the photo's page can also show an AI photo review describing what is "
            "visible. It is AI-generated, not an assessment by your doctor or nurse."]),
    dict(id="upload-limits", cat="upload", q="Why didn't my photo get a measurement?",
         a=["A size in cm² is recorded only when both of these are true:",
            "- the wound outline was found and passed validation, and",
            "- the photo has a confirmed ruler or sticker scale.",
            "Without a confirmed scale the outline can still be shown, but no size is recorded. If the outline could "
            "not be found, you can draw a box around the wound on the photo's page. A missing measurement is never "
            "treated as zero or as healed."],
         go=("portal.upload", "Upload Wound Photo", "")),
    # ------------------------------------------------------------------ progress
    dict(id="graph", cat="progress", popular=True, q="How do I read the Healing Progress graph?",
         a=["The graph shows the measured wound area (cm²) of each photo over time, in the order the photos were taken.",
            "A smaller area is an observation from your photos. Only your doctor or nurse can judge how your wound is "
            "healing."],
         go=("portal.timeline", "Healing Progress", "")),
    dict(id="graph-points", cat="progress", q="What are the measurement points on the graph?",
         a=["Each point is one photo with a valid measurement: a validated wound outline and a confirmed scale. "
            "Points are placed by the date each photo was taken."]),
    dict(id="graph-missing", cat="progress", popular=True, q="Why are some of my photos not on the graph?",
         a=["Photos without a valid measurement are listed but not plotted. The reason is shown next to the photo:",
            "- No confirmed ruler or sticker scale.",
            "- No validated wound outline.",
            "- Possible closure (not plotted as 0 cm²): the AI suggested the wound may be closed; this needs your "
            "clinician to confirm.",
            "You can fix the first two on the photo's page by confirming a scale or drawing a box around the wound."]),
    dict(id="graph-gaps", cat="progress", q="What does a missing measurement mean?",
         a=["It only means the photo could not be measured. It does not mean the wound got smaller, bigger or healed. "
            "The graph simply has no point for that date."]),
    dict(id="compare", cat="progress", q="How do I compare two wound photos?",
         a=["In Healing Progress, choose two photos of the same wound to see them side by side. Size is compared only "
            "when both photos have a valid measurement; otherwise only what can be seen (for example tissue colour "
            "shares) is described."],
         go=("portal.timeline", "Healing Progress", "")),
    dict(id="calibration", cat="progress", q="What is measurement calibration?",
         a=["Calibration tells WoundScan AI how many pixels make one centimetre in a photo. You confirm it by checking "
            "the ruler or calibration sticker the app found, or by drawing a line along your ruler.",
            "Every photo needs its own scale, because the camera distance changes. A scale is never copied from an "
            "earlier photo."]),
    # ------------------------------------------------------------------ treatment
    dict(id="treatment-add", cat="treatment", q="How do I add a treatment record?",
         a=["Open Treatment Tracker, go to Treatments and add one: its name, category, the wound it is for, start date "
            "and, if you know them, expected end and review dates.",
            "Records are what you enter from your care team's instructions. WoundScan AI never suggests or prescribes "
            "treatments."],
         go=("portal.treatments", "Treatment Tracker", "")),
    dict(id="treatment-meds", cat="treatment", q="How do I manage my medication information?",
         a=["In Treatment Tracker > Medications you can add a medicine with its dose, how often you take it, route and "
            "dates, edit it, save an end date when you stop, or archive it.",
            "Prescriptions recorded by a clinician are marked as verified and can only be changed by them."],
         go=("portal.treatments", "Treatment Tracker", "")),
    dict(id="treatment-dressing", cat="treatment", q="How do I record a dressing change?",
         a=["In Treatment Tracker > Dressings, add the date, type of dressing, who changed it and any observations. "
            "You can also enter the next planned dressing date.",
            "A planned date that passes without a record shows as 'no record'. It is only marked missed if you "
            "confirm that yourself."],
         go=("portal.treatments", "Treatment Tracker", "")),
    dict(id="treatment-history", cat="treatment", q="Where can I see my treatment history?",
         a=["The Timeline tab lists your treatments, medicines, dressing changes, photos and measurements in date "
            "order. Archived records stay in your history and can be restored."]),
    # ------------------------------------------------------------------ journal
    dict(id="journal-new", cat="journal", popular=True, q="How do I write a daily journal entry?",
         a=["Open Daily Wound Journal and start a new entry. Choose the wound, then record what you noticed today. "
            "You can save it as a draft and finish it later.",
            "Entries are your own observations. They are not clinical findings."],
         go=("portal.journal", "Daily Wound Journal", "")),
    dict(id="journal-pain", cat="journal", q="How do I record pain and symptoms?",
         a=["In an entry, rate pain from 0 to 10, describe discomfort, and mark changes such as redness, swelling, "
            "discharge or odour as not noticed, present, less than before or more than before.",
            "If you notice severe or worsening symptoms, contact your doctor or nurse; the journal does not alert "
            "anyone."]),
    dict(id="journal-photo", cat="journal", q="Can I add photos to a journal entry?",
         a=["Yes. From the entry you can take or choose a photo; it goes through the normal photo check-in and is "
            "attached to the entry. The photo also appears in your photo history and Healing Progress."]),
    dict(id="journal-voice", cat="journal", q="Can I use my voice in the journal?",
         a=["Yes, where your browser supports it. You can dictate text instead of typing, in the voice language chosen "
            "in Settings. You can also save a voice recording with the entry, but only after you tick the consent box."]),
    # ------------------------------------------------------------------ reminders
    dict(id="rem-create", cat="reminders", popular=True, q="How do I create a care reminder?",
         a=["Open Care Reminders and choose New reminder. Give it a title, choose the kind (for example medication, "
            "dressing change or wound photo check-in), a date and an optional time, and the wound it is for.",
            "For medicines and dressings, use your care team's instructions. WoundScan AI never sets doses."],
         go=("portal.reminders", "Care Reminders", "")),
    dict(id="rem-repeat", cat="reminders", q="Can reminders repeat?",
         a=["Yes. A reminder can repeat every day, every few days, weekly on chosen days or monthly on the same date, "
            "with an optional end date. You can pause, resume or cancel a repeating reminder."]),
    dict(id="rem-snooze", cat="reminders", q="How do I snooze or reschedule an activity?",
         a=["Open the activity in Care Reminders and choose Snooze or reschedule. Snoozing hides the alert for a while; "
            "rescheduling moves just that one activity to a new date or time, and the original time is kept in its "
            "history."]),
    dict(id="rem-done", cat="reminders", q="How do I mark an activity as done?",
         a=["Press Mark done on the activity. An activity counts as completed only when you mark it done. If its time "
            "passes without that, it shows as awaiting confirmation, never as missed."]),
    dict(id="rem-consistency", cat="reminders", q="What is the Care Consistency Tracker?",
         a=["It shows the share of your scheduled activities that you marked as done. Cancelled activities are left "
            "out. It describes your recorded activity, not how your wound is healing."]),
    dict(id="rem-alerts", cat="reminders", popular=True, q="How do reminder alerts and notifications work?",
         a=["When an activity is due, a banner appears at the top of WoundScan AI pages and it is added to "
            "Notifications. If you switch on browser notifications in Settings, your browser also shows a system "
            "notification.",
            "Alerts only appear while WoundScan AI is open in a browser tab (it can be in the background). WoundScan "
            "AI does not send e-mail, SMS or phone push messages.",
            "Choose which reminder kinds alert you, set quiet hours, or snooze alerts in Settings > Notifications."],
         go=("portal.settings", "Notification settings", "#notifications")),
    # ------------------------------------------------------------------ reports
    dict(id="report-generate", cat="reports", popular=True, q="How do I generate a medical report?",
         a=["Open Medical Reports, find the wound and choose Generate. Each report is saved as a new version; earlier "
            "versions are kept.",
            "If AI is available you can include an AI-written summary; otherwise the summary is built from your "
            "recorded data."],
         go=("portal.reports", "Medical Reports", "")),
    dict(id="report-download", cat="reports", q="How do I download or print a report?",
         a=["Open the report and use the PDF buttons to view it in the browser or download it. From the browser's PDF "
            "viewer you can print it or share the file with your care team."]),
    dict(id="report-sections", cat="reports", q="What is in a medical report?",
         a=["A report contains your details, the wound and its ID, measured photos and the progress figures that can "
            "be calculated from them, treatments and medicines (patient-reported and verified are marked "
            "separately), medical history, a summary, and, if you allow it in Settings, your journal.",
            "There is also a section where a clinician can record a review."]),
    # ------------------------------------------------------------------ assistant
    dict(id="ai-ask", cat="assistant", popular=True, q="What can I ask the WoundScan AI assistant?",
         a=["Open it with the round button at the bottom right of any page. You can ask about your own records (your "
            "photos, measurements, journal, treatments and reports), general wound-care questions, and how to use "
            "WoundScan AI.",
            "Conversations are saved to your account, and only you can see them."]),
    dict(id="ai-lang", cat="assistant", q="Which languages does the assistant support?",
         a=["English, Tamil (தமிழ்), Telugu (తెలుగు) and Kannada (ಕನ್ನಡ). It answers in the language you write in, or "
            "you can choose a reply language in the assistant or in Settings > Personalisation."]),
    dict(id="ai-voice", cat="assistant", q="Can I speak my question?",
         a=["Yes, if your browser supports speech recognition: press the microphone button (Speak your question) and "
            "talk. Check the text before you send it."]),
    dict(id="ai-listen", cat="assistant", q="Can the assistant read its answers aloud?",
         a=["Yes. Press Listen under an answer to hear it with your browser's voice; you can pause and resume."]),
    dict(id="ai-limits", cat="assistant", q="What are the limits of the AI assistant?",
         a=["The assistant is an AI, not a doctor, nurse or support agent. It does not diagnose, prescribe or change "
            "your treatment, and it can make mistakes.",
            "It cannot see or change your account settings or fix technical problems. For those, send a support "
            "request from this page. For worrying symptoms, contact your doctor or nurse."]),
    # ------------------------------------------------------------------ settings
    dict(id="theme", cat="settings", q="How do I change the theme or use Dark Mode?",
         a=["Go to Settings > Appearance and choose Light, Dark or System default. Changes apply straight away on "
            "every page."],
         go=("portal.settings", "Appearance", "#appearance")),
    dict(id="language", cat="settings", q="Can I use WoundScan AI in Tamil, Telugu or Kannada?",
         a=["The app's pages and this help centre are in English for now; the other interface languages are listed "
            "in Settings as not yet available.",
            "The assistant already answers in Tamil, Telugu and Kannada, and voice input in the journal and Care "
            "Reminders can use those languages where your browser supports them."],
         go=("portal.settings", "Personalisation", "#personal")),
    dict(id="comfort", cat="settings", popular=True, q="What is Smart Comfort Mode?",
         a=["Smart Comfort Mode makes pages bigger, clearer and calmer: larger text, bigger buttons that are easier to "
            "tap, more space between controls, and stronger focus outlines. Turn it on in Settings > Accessibility.",
            "There you can also choose text size, high contrast and reduce motion."],
         go=("portal.settings", "Accessibility", "#accessibility")),
    dict(id="notif-prefs", cat="settings", q="Where are my notification settings?",
         a=["Settings > Notifications. Choose which reminder kinds alert you, set quiet hours, switch browser "
            "notifications on or off, or snooze alerts. The Notifications page uses the same settings."],
         go=("portal.settings", "Notifications", "#notifications")),
    dict(id="security", cat="settings", q="How do I keep my account secure?",
         a=["Use a password of at least 8 characters that you don't use elsewhere, and change it in Settings > Account "
            "if you think someone else knows it. Always sign out on shared devices.",
            "Notifications lists sign-ins to your account, and also wrong-password attempts."]),
    dict(id="privacy", cat="settings", q="How is my data kept private, and can I download it?",
         a=["Your records are only visible to your account. In Settings > Privacy & Security you choose whether the "
            "assistant may read your records and whether your journal appears in reports.",
            "Download my data gives you a file with everything stored for your account. You can also ask for your "
            "account to be deleted there; nothing is deleted straight away."],
         go=("portal.settings", "Privacy & Security", "#privacy")),
]

GUIDES = [
    dict(id="guide-first-photo", icon="camera", cat="upload", title="How to upload your first wound photograph",
         lead="Register your wound and get its first measurement in a few minutes.",
         steps=[("Prepare", "Place a ruler or the calibration sticker beside the wound, on the skin. Find even light "
                            "without flash."),
                ("Open Upload Wound Photo", "Choose it in the sidebar. If this is your first wound, enter where it is."),
                ("Choose or take the photo", "Hold the camera straight above the wound and keep the ruler in view."),
                ("Mark and calibrate", "Mark the wound if asked, then confirm the ruler or sticker line so the size can "
                                       "be measured in cm²."),
                ("Analyse and review", "Press Analyse. The photo's page shows the outline, the area and the photo "
                                       "quality.")],
         tips=["Without a confirmed scale, the outline is shown but no size is recorded.",
               "Use the same distance and angle every time."],
         go=("portal.upload", "Upload a photo", "")),
    dict(id="guide-follow-up", icon="image-plus", cat="upload",
         title="How to add a follow-up photograph to an existing wound",
         lead="Each new photo of the same wound adds a point to its Healing Progress.",
         steps=[("Open Upload Wound Photo", "Or choose Upload photo on the wound in My Wounds."),
                ("Check the wound", "Make sure the right wound is selected at the top. Photos are only compared with "
                                    "photos of the same wound."),
                ("Set the date", "If the photo was taken earlier, enter when it was taken."),
                ("Calibrate and analyse", "Confirm the ruler or sticker on this photo too; each photo needs its own "
                                          "scale."),
                ("Compare", "Open Healing Progress to see the new point and compare it with an earlier photo.")],
         tips=["A weekly photo keeps your healing curve up to date."],
         go=("portal.upload", "Upload a photo", "")),
    dict(id="guide-graph", icon="chart", cat="progress", title="How to understand your Healing Progress graph",
         lead="What the points, gaps and labels mean.",
         steps=[("Open Healing Progress", "Choose the wound if you have more than one."),
                ("Read the points", "Each point is a photo with a validated outline and a confirmed scale, placed by the "
                                    "date the photo was taken."),
                ("Check unplotted photos", "Photos without a measurement are listed with the reason, for example 'No "
                                           "confirmed ruler or sticker scale'."),
                ("Fix what you can", "Open such a photo to confirm a scale or draw a box around the wound."),
                ("Compare photos", "Pick two photos to see them side by side.")],
         tips=["A missing point never means zero or healed.",
               "A smaller area is an observation; your doctor or nurse judges healing."],
         go=("portal.timeline", "Open Healing Progress", "")),
    dict(id="guide-reminder", icon="alarm", cat="reminders", title="How to create a recurring care reminder",
         lead="Set up a schedule from your care team's instructions.",
         steps=[("Open Care Reminders", "Choose New reminder."),
                ("Describe it", "Enter a title and choose the kind, for example Dressing change."),
                ("Set the first date and time", "The time is optional; untimed reminders alert from your preferred time "
                                                "in Settings."),
                ("Choose how it repeats", "Every day, every few days, weekly on chosen days or monthly. Add an end date "
                                          "if you know it."),
                ("Save", "If it overlaps with another activity, you are told before saving.")],
         tips=["Mark each activity done when you finish it.",
               "Alerts appear while WoundScan AI is open; turn on browser notifications in Settings."],
         go=("portal.reminders", "Open Care Reminders", "")),
    dict(id="guide-report", icon="download", cat="reports", title="How to download a medical report",
         lead="Create a PDF of a wound's records for your care team.",
         steps=[("Open Medical Reports", "Each of your wounds is listed with its earlier reports."),
                ("Generate", "Choose Generate for the wound. A new version is saved; older ones stay available."),
                ("Review", "The report opens in WoundScan AI. Check your details and medicines."),
                ("Download", "Use the PDF buttons to view it in your browser or download the file.")],
         tips=["Update your medical history and medicines on the Medical Reports page before generating."],
         go=("portal.reports", "Open Medical Reports", "")),
    dict(id="guide-journal", icon="book", cat="journal", title="How to write your daily journal check-in",
         lead="Record how your wound and you felt today in a couple of minutes.",
         steps=[("Open Daily Wound Journal", "Start a new entry and choose the wound."),
                ("Rate pain", "Choose 0 to 10, and describe any discomfort."),
                ("Note changes", "Mark changes such as redness or swelling, and write anything else you noticed."),
                ("Add a photo if you like", "It goes through the normal photo check-in and is attached to the entry."),
                ("Save", "Save the entry, or keep it as a draft to finish later.")],
         tips=["You can dictate instead of typing where your browser supports voice input."],
         go=("portal.journal", "Open the journal", "")),
]

POPULAR_SEARCHES = ["upload a photo", "measurement", "healing graph", "reminder", "download report", "dark mode"]

ASK_AI_PROMPTS = ["How do I add a follow-up photo to my wound?", "Why is my photo not on the Healing Progress graph?",
                  "How do I create a repeating dressing reminder?", "How do I download my medical report?"]
