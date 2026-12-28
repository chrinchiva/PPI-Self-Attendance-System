"""Bot texts: Khmer (km) and English (en). Missing km keys fall back to en."""
T = {
 "en": {
  "welcome": "Welcome to PPI Attendance.\nPrivacy: your location is read ONLY when you check in/out, never tracked continuously.\nIf admin sent you an invite link, open it. Otherwise share your phone number to register.",
  "share_phone": "📱 Share phone number", "ask_code": "Enter your Teacher ID:",
  "bad_code": "Teacher ID not found or already linked. Contact admin.",
  "pending": "✅ Registered. Waiting for admin approval.", "not_approved": "Your account is not approved yet.",
  "invite_ok": "✅ Linked to {name}. You are approved - welcome!", "invite_pending": "✅ Linked to {name}. Waiting for admin approval.",
  "invite_bad": "❌ Invite link is invalid or already used. Ask admin for a new link.",
  "invite_taken": "This Telegram account is already linked to another teacher.",
  "menu": "Main menu",
  "b_classes": "📚 Today's classes", "b_start": "▶️ Start Teaching", "b_end": "⏹ End Teaching", "b_sa": "👥 Students",
  "b_leave": "📝 Leave", "b_today": "📅 My Today", "b_history": "🗂 History", "b_settings": "⚙️ Settings",
  "b_cancel": "✖ Cancel", "b_close": "✖ Close", "b_refresh": "🔄 Refresh",
  "today_title": "📚 Your classes today ({d})\n⚪ not started · 🟢 teaching · ✅ done\nTap a class:",
  "no_classes": "No classes scheduled for you today. Use ▶️ Start Teaching to pick a session manually.",
  "holiday": "Today is a holiday / no-class day.", "on_leave": "🏖 You are on approved leave today.",
  "confirm_start": "▶️ {label}\nSend your CURRENT location with the button below (or Cancel).",
  "ask_loc": "Tap the button to send your CURRENT location (do not forward).",
  "send_loc": "📍 Send my location",
  "pick_session": "Choose session:", "pick_class": "Choose class:", "pick_subject": "Choose subject:",
  "checked_in": "✅ Teaching started at {t}. Distance {d} m.{late}", "late": " ⚠️ Late {m} min.",
  "checked_out": "✅ Teaching ended. Duration {m} min.{early}", "early": " ⚠️ Ended early.",
  "outside": "❌ You are {d} m from campus (limit {r} m). Cannot register.",
  "already_open": "You already have an open session. End it first.", "duplicate": "Already registered for this session today.",
  "no_open": "No open session.", "old_location": "❌ Location is too old. Send a fresh one.",
  "forwarded_location": "❌ Forwarded locations are not accepted.", "bad_slot": "Invalid session.",
  "no_sessions": "No sessions configured.", "today_none": "No records today.", "cancelled": "Cancelled.",
  "teach_actions": "{label}\nWhat next?", "b_do_sa": "👥 Student attendance", "b_do_end": "⏹ End teaching",
  "sa_pick": "Choose a session for student attendance:", "sa_need_start": "Start teaching first, then take student attendance.",
  "sa_none": "This class has no students yet. Ask admin to add students.",
  "sa_head": "👥 {cls}\n{label}\n✅ {p}  ❌ {a}  🕒 {l}  📝 {m}  (total {n})\nTap a name to change: ✅→❌→🕒→📝",
  "b_allp": "✅ All present", "b_submit": "📤 Submit", "sa_locked": "🔒 Attendance is locked (too long after the session). Contact admin.",
  "sa_notyours": "This is not your class session.",
  "survey": "📋 Attendance submitted: ✅ {p}  ❌ {a}  🕒 {l}  📝 {m}\nAny issues in this session? (tap, then Done)",
  "i_none": "👍 No issue", "i_equipment": "🔧 No equipment", "i_room": "🏫 Room problem", "i_few_students": "👥 Few students", "i_other": "… Other",
  "b_done": "✔ Done", "saved": "✅ Saved.", "error": "⚠️ Something went wrong. Please try again.",
  "lv_kind": "📝 Leave request - choose type:", "lv_date": "Which start date?", "lv_days": "How many days?",
  "lv_reason": "Type the reason (or tap Skip):", "b_skip": "Skip",
  "lv_sick": "🤒 Sick", "lv_personal": "🏠 Personal", "lv_mission": "🚗 Mission/official", "lv_other": "… Other",
  "lv_sent": "✅ Leave request sent: {a} → {b}. You will be notified.", "lv_overlap": "You already have a leave request for these dates.",
  "lv_list": "Your recent requests:", "lv_none": "No leave requests yet.", "b_lv_new": "➕ New request", "b_lv_cancel": "🗑 Cancel #{i}",
  "lv_decided": "📝 Leave {a}→{b}: {s}{c}", "lv_new_head": "📝 {name} requests {kind} leave {a} → {b}\nReason: {r}",
  "set_title": "⚙️ Settings", "b_lang": "🌐 Language: {x}", "b_notify": "🔔 Reminders: {x}", "on": "ON", "off": "OFF",
  "b_admin": "🔧 System settings", "b_pending": "👤 Pending approvals", "adm_title": "🔧 System settings (admin)",
  "no_pending": "No pending registrations.", "approved_tg": "✅ Your account is approved. Send /start.",
  "reminder_open": "📚 Open today's classes", "not_admin": "Admin only.",
  "history": "Last records:",
 },
 "km": {
  "welcome": "សូមស្វាគមន៍មកកាន់ប្រព័ន្ធវត្តមាន PPI។\nឯកជនភាព៖ ទីតាំងត្រូវបានអានតែពេលចុះឈ្មោះចូល/ចេញប៉ុណ្ណោះ។\nបើអ្នកគ្រប់គ្រងផ្ញើតំណភ្ជាប់អញ្ជើញ សូមបើកវា។ បើមិនដូច្នេះទេ សូមចែករំលែកលេខទូរស័ព្ទ។",
  "share_phone": "📱 ចែករំលែកលេខទូរស័ព្ទ", "ask_code": "បញ្ចូលលេខកូដគ្រូ (Teacher ID)៖",
  "bad_code": "រកមិនឃើញលេខកូដ ឬត្រូវបានភ្ជាប់រួចហើយ។ សូមទាក់ទងអ្នកគ្រប់គ្រង។",
  "pending": "✅ បានចុះឈ្មោះ។ រង់ចាំការអនុម័តពីអ្នកគ្រប់គ្រង។", "not_approved": "គណនីរបស់អ្នកមិនទាន់ត្រូវបានអនុម័តទេ។",
  "invite_ok": "✅ បានភ្ជាប់ជាមួយ {name}។ អ្នកត្រូវបានអនុម័ត - ស្វាគមន៍!", "invite_pending": "✅ បានភ្ជាប់ជាមួយ {name}។ រង់ចាំការអនុម័ត។",
  "invite_bad": "❌ តំណអញ្ជើញមិនត្រឹមត្រូវ ឬបានប្រើរួចហើយ។ សូមសុំតំណថ្មីពីអ្នកគ្រប់គ្រង។",
  "invite_taken": "គណនីតេឡេក្រាមនេះត្រូវបានភ្ជាប់ជាមួយគ្រូផ្សេងរួចហើយ។",
  "menu": "ម៉ឺនុយ",
  "b_classes": "📚 ថ្នាក់ថ្ងៃនេះ", "b_start": "▶️ ចាប់ផ្តើមបង្រៀន", "b_end": "⏹ បញ្ចប់ការបង្រៀន", "b_sa": "👥 សិស្ស",
  "b_leave": "📝 សុំច្បាប់", "b_today": "📅 ថ្ងៃនេះ", "b_history": "🗂 ប្រវត្តិ", "b_settings": "⚙️ ការកំណត់",
  "b_cancel": "✖ បោះបង់", "b_close": "✖ បិទ", "b_refresh": "🔄 ផ្ទុកឡើងវិញ",
  "today_title": "📚 ថ្នាក់បង្រៀនថ្ងៃនេះ ({d})\n⚪ មិនទាន់ចាប់ផ្តើម · 🟢 កំពុងបង្រៀន · ✅ រួចរាល់\nចុចលើថ្នាក់៖",
  "no_classes": "ថ្ងៃនេះគ្មានថ្នាក់តាមកាលវិភាគទេ។ ប្រើ ▶️ ចាប់ផ្តើមបង្រៀន ដើម្បីជ្រើសដោយខ្លួនឯង។",
  "holiday": "ថ្ងៃនេះជាថ្ងៃឈប់សម្រាក។", "on_leave": "🏖 ថ្ងៃនេះអ្នកមានច្បាប់ដែលបានអនុម័ត។",
  "confirm_start": "▶️ {label}\nសូមផ្ញើទីតាំងបច្ចុប្បន្នដោយប៊ូតុងខាងក្រោម (ឬបោះបង់)។",
  "ask_loc": "ចុចប៊ូតុងដើម្បីផ្ញើទីតាំងបច្ចុប្បន្ន (កុំ Forward)។",
  "send_loc": "📍 ផ្ញើទីតាំងរបស់ខ្ញុំ",
  "pick_session": "ជ្រើសរើសម៉ោងបង្រៀន៖", "pick_class": "ជ្រើសរើសថ្នាក់៖", "pick_subject": "ជ្រើសរើសមុខវិជ្ជា៖",
  "checked_in": "✅ ចាប់ផ្តើមបង្រៀនម៉ោង {t}។ ចម្ងាយ {d} ម។{late}", "late": " ⚠️ យឺត {m} នាទី។",
  "checked_out": "✅ បញ្ចប់ការបង្រៀន។ រយៈពេល {m} នាទី។{early}", "early": " ⚠️ ចេញមុនម៉ោង។",
  "outside": "❌ អ្នកនៅឆ្ងាយពីសាលា {d} ម (កំណត់ {r} ម)។ មិនអាចចុះឈ្មោះបានទេ។",
  "already_open": "អ្នកមានម៉ោងបង្រៀនកំពុងបើក។ សូមបញ្ចប់ជាមុនសិន។", "duplicate": "បានចុះឈ្មោះម៉ោងនេះរួចហើយនៅថ្ងៃនេះ។",
  "no_open": "មិនមានម៉ោងបង្រៀនកំពុងបើកទេ។", "old_location": "❌ ទីតាំងចាស់ពេក។ សូមផ្ញើថ្មី។",
  "forwarded_location": "❌ មិនទទួលទីតាំងដែល Forward ទេ។", "bad_slot": "ម៉ោងមិនត្រឹមត្រូវ។",
  "no_sessions": "មិនទាន់កំណត់ម៉ោងបង្រៀន។", "today_none": "គ្មានកំណត់ត្រាថ្ងៃនេះទេ។", "cancelled": "បានបោះបង់។",
  "teach_actions": "{label}\nបន្ទាប់ពីនេះ?", "b_do_sa": "👥 វត្តមានសិស្ស", "b_do_end": "⏹ បញ្ចប់ការបង្រៀន",
  "sa_pick": "ជ្រើសរើសម៉ោងសម្រាប់វត្តមានសិស្ស៖", "sa_need_start": "សូមចាប់ផ្តើមបង្រៀនជាមុនសិន បន្ទាប់មកចុះវត្តមានសិស្ស។",
  "sa_none": "ថ្នាក់នេះមិនទាន់មានសិស្សទេ។ សូមឱ្យអ្នកគ្រប់គ្រងបន្ថែម។",
  "sa_head": "👥 {cls}\n{label}\n✅ {p}  ❌ {a}  🕒 {l}  📝 {m}  (សរុប {n})\nចុចឈ្មោះដើម្បីប្តូរ៖ ✅→❌→🕒→📝",
  "b_allp": "✅ មកទាំងអស់", "b_submit": "📤 បញ្ជូន", "sa_locked": "🔒 វត្តមានត្រូវបានចាក់សោ (យូរពេកក្រោយម៉ោងបង្រៀន)។ សូមទាក់ទងអ្នកគ្រប់គ្រង។",
  "sa_notyours": "នេះមិនមែនជាម៉ោងបង្រៀនរបស់អ្នកទេ។",
  "survey": "📋 បានបញ្ជូនវត្តមាន៖ ✅ {p}  ❌ {a}  🕒 {l}  📝 {m}\nមានបញ្ហាអ្វីក្នុងម៉ោងនេះទេ? (ចុច រួចចុច រួចរាល់)",
  "i_none": "👍 គ្មានបញ្ហា", "i_equipment": "🔧 ខ្វះឧបករណ៍", "i_room": "🏫 បញ្ហាបន្ទប់", "i_few_students": "👥 សិស្សតិច", "i_other": "… ផ្សេងៗ",
  "b_done": "✔ រួចរាល់", "saved": "✅ បានរក្សាទុក។", "error": "⚠️ មានបញ្ហា។ សូមព្យាយាមម្តងទៀត។",
  "lv_kind": "📝 សុំច្បាប់ - ជ្រើសប្រភេទ៖", "lv_date": "ចាប់ពីថ្ងៃណា?", "lv_days": "ប៉ុន្មានថ្ងៃ?",
  "lv_reason": "សរសេរមូលហេតុ (ឬចុចរំលង)៖", "b_skip": "រំលង",
  "lv_sick": "🤒 ឈឺ", "lv_personal": "🏠 ផ្ទាល់ខ្លួន", "lv_mission": "🚗 បេសកកម្ម", "lv_other": "… ផ្សេងៗ",
  "lv_sent": "✅ បានផ្ញើសំណើច្បាប់៖ {a} → {b}។ អ្នកនឹងទទួលដំណឹង។", "lv_overlap": "អ្នកមានសំណើច្បាប់ក្នុងកាលបរិច្ឆេទទាំងនេះរួចហើយ។",
  "lv_list": "សំណើថ្មីៗរបស់អ្នក៖", "lv_none": "មិនទាន់មានសំណើច្បាប់ទេ។", "b_lv_new": "➕ សំណើថ្មី", "b_lv_cancel": "🗑 បោះបង់ #{i}",
  "lv_decided": "📝 ច្បាប់ {a}→{b}៖ {s}{c}", "lv_new_head": "📝 {name} សុំច្បាប់ {kind} {a} → {b}\nមូលហេតុ៖ {r}",
  "set_title": "⚙️ ការកំណត់", "b_lang": "🌐 ភាសា៖ {x}", "b_notify": "🔔 ការរំលឹក៖ {x}", "on": "បើក", "off": "បិទ",
  "b_admin": "🔧 ការកំណត់ប្រព័ន្ធ", "b_pending": "👤 រង់ចាំអនុម័ត", "adm_title": "🔧 ការកំណត់ប្រព័ន្ធ (អ្នកគ្រប់គ្រង)",
  "no_pending": "គ្មានការចុះឈ្មោះរង់ចាំទេ។", "approved_tg": "✅ គណនីរបស់អ្នកត្រូវបានអនុម័ត។ សូមផ្ញើ /start។",
  "reminder_open": "📚 បើកថ្នាក់ថ្ងៃនេះ", "not_admin": "សម្រាប់អ្នកគ្រប់គ្រងប៉ុណ្ណោះ។",
  "history": "កំណត់ត្រាថ្មីៗ៖",
 },
}


# ---- student side ----
T["en"].update({
  "stu_ok": "✅ Linked: {name} ({cls}).\nYou can check in to class with your location and see your attendance.",
  "stu_menu": "Student menu",
  "sb_checkin": "📍 Check in to class", "sb_att": "📊 My attendance", "sb_lang": "🌐 Language",
  "no_session": "No session of your class is open right now. Ask your teacher to start teaching first.",
  "stu_left": "ℹ️ You are no longer an active student (dropped out or graduated). Check-in is closed. Ask the admin if this is a mistake.",
  "sc_ask": "📍 {label}\nSend your CURRENT location to check in (or Cancel).",
  "sc_ok": "✅ Checked in ({status}) at {t}. Distance {d} m.",
  "sc_already": "You are already checked in for this class.",
  "sc_perm": "Your teacher marked you as Permission for this session.",
  "st_present": "Present", "st_late": "Late", "st_absent": "Absent", "st_permission": "Permission",
  "sa_my": "📊 My attendance\n✅ {p}  ❌ {a}  🕒 {l}  📝 {m}\nAttendance rate: {r}\n\nRecent:\n{lines}",
  "sa_my_none": "No attendance records yet.",
})
T["km"].update({
  "stu_ok": "✅ បានភ្ជាប់៖ {name} ({cls})។\nអ្នកអាចចុះវត្តមានដោយទីតាំង និងមើលវត្តមានរបស់អ្នក។",
  "stu_menu": "ម៉ឺនុយសិស្ស",
  "sb_checkin": "📍 ចុះវត្តមានថ្នាក់", "sb_att": "📊 វត្តមានរបស់ខ្ញុំ", "sb_lang": "🌐 ភាសា",
  "no_session": "ពេលនេះគ្មានម៉ោងបង្រៀនរបស់ថ្នាក់អ្នកទេ។ សូមឱ្យគ្រូចាប់ផ្តើមបង្រៀនជាមុន។",
  "stu_left": "ℹ️ អ្នកលែងជាសិស្សសកម្មហើយ (បោះបង់ការសិក្សា ឬបញ្ចប់ការសិក្សា)។ មិនអាចចុះវត្តមានបានទេ។ សូមទាក់ទងអ្នកគ្រប់គ្រង ប្រសិនបើមានកំហុស។",
  "sc_ask": "📍 {label}\nសូមផ្ញើទីតាំងបច្ចុប្បន្នដើម្បីចុះវត្តមាន (ឬបោះបង់)។",
  "sc_ok": "✅ បានចុះវត្តមាន ({status}) ម៉ោង {t}។ ចម្ងាយ {d} ម។",
  "sc_already": "អ្នកបានចុះវត្តមានថ្នាក់នេះរួចហើយ។",
  "sc_perm": "គ្រូបានកំណត់អ្នកជាមានច្បាប់សម្រាប់ម៉ោងនេះ។",
  "st_present": "មក", "st_late": "យឺត", "st_absent": "អវត្តមាន", "st_permission": "មានច្បាប់",
  "sa_my": "📊 វត្តមានរបស់ខ្ញុំ\n✅ {p}  ❌ {a}  🕒 {l}  📝 {m}\nអត្រាវត្តមាន៖ {r}\n\nថ្មីៗ៖\n{lines}",
  "sa_my_none": "មិនទាន់មានកំណត់ត្រាវត្តមានទេ។",
})



# ---- v3.4: schedule, profile, registration, on-time / too-late ----
T["en"].update({
  "b_schedule": "🗓 My schedule", "b_profile": "👤 My profile",
  "on_time": " 🟢 On time.", "double": "\n⏸ Double period: one check-in covers {label} (until {end}).",
  "skipped": "\n⚠️ {late} min late for {first}: that part counts as missed (limit {max} min).",
  "too_late": "⛔ You are {m} min late - more than {max} min after the session start. Check-in is closed and this "
              "session counts as missed. Your head/admin has been informed. If you did teach, ask the admin to correct it.",
  "holiday_r": "🚫 No classes today: {r}",
  "boss_late": "🕒 {name} checked in {m} min late: {label}",
  "test_rec": "🧪 TEST MODE - this is a test record: it is not counted in reports and the admin can delete it.",
  "boss_too_late": "⛔ {name} tried to check in {m} min late (limit {max}) - blocked: {label}",
  "prof_t": "👤 <b>{name}</b> ({code})\nFaculty: {fac}\nRole: {role}\nPhone: {phone}\nEmail: {email}\nPosition: {pos}\nDegree: {deg}\nSpecialty: {spec}",
  "b_photo": "📷 Change my photo", "ask_photo": "Send ONE photo of your face (as a photo, not a file). Or Cancel.",
  "photo_ok": "✅ Photo saved.", "photo_bad": "❌ Please send a photo (JPG/PNG under 3 MB).",
  "sb_schedule": "🗓 My schedule", "sb_profile": "👤 My profile", "sb_register": "📝 Complete registration",
  "reg_intro": "📝 Registration - {n} steps. You can Cancel at any time and continue later.",
  "reg_gender": "1) Gender:", "g_male": "👨 Male", "g_female": "👩 Female", "g_other": "Other",
  "reg_dob": "2) Date of birth (day/month/year), e.g. 31/05/2005:", "reg_dob_bad": "❌ Write the date like 31/05/2005.",
  "reg_phone": "3) Your phone number - tap the button, or type it:", "reg_share": "📱 Share my phone",
  "reg_parent": "4) Parent / guardian name:", "reg_pphone": "5) Parent / guardian phone:",
  "reg_address": "6) Address (village, commune, district, province):",
  "reg_photo": "7) Send a clear photo of your face (as a photo):", "b_skip_step": "⏭ Skip",
  "reg_done": "✅ Registration complete. Thank you!", "reg_phone_bad": "❌ That does not look like a phone number.",
  "sprof": "👤 <b>{name}</b> ({code})\nClass: {cls}\nGender: {g}\nDate of birth: {dob}\nPhone: {phone}\n"
           "Parent/guardian: {pn} {pp}\nAddress: {addr}\nPhoto: {photo}\n{todo}",
  "sprof_todo": "⚠️ Missing: {x}. Tap 📝 Complete registration.", "yes": "✅", "no": "—",
})
T["km"].update({
  "b_schedule": "🗓 កាលវិភាគខ្ញុំ", "b_profile": "👤 ព័ត៌មានខ្ញុំ",
  "on_time": " 🟢 ទាន់ម៉ោង។", "double": "\n⏸ ម៉ោងភ្ជាប់គ្នា៖ ចុះវត្តមានតែម្តងសម្រាប់ {label} (ដល់ម៉ោង {end})។",
  "skipped": "\n⚠️ យឺត {late} នាទីសម្រាប់ {first}៖ ផ្នែកនោះរាប់ជាអវត្តមាន (កំណត់ {max} នាទី)។",
  "too_late": "⛔ អ្នកយឺត {m} នាទី - លើស {max} នាទីក្រោយម៉ោងចាប់ផ្តើម។ ការចុះវត្តមានត្រូវបានបិទ ហើយម៉ោងនេះរាប់ជាអវត្តមាន។ "
              "ប្រធាន/អ្នកគ្រប់គ្រងបានទទួលដំណឹង។ បើអ្នកបានបង្រៀន សូមស្នើអ្នកគ្រប់គ្រងកែតម្រូវ។",
  "holiday_r": "🚫 ថ្ងៃនេះគ្មានថ្នាក់៖ {r}",
  "prof_t": "👤 <b>{name}</b> ({code})\nដេប៉ាតឺម៉ង់៖ {fac}\nតួនាទី៖ {role}\nទូរស័ព្ទ៖ {phone}\nអ៊ីមែល៖ {email}\nមុខតំណែង៖ {pos}\nសញ្ញាបត្រ៖ {deg}\nជំនាញ៖ {spec}",
  "b_photo": "📷 ប្តូររូបថតខ្ញុំ", "ask_photo": "សូមផ្ញើរូបថតមុខមួយ (ជារូបថត មិនមែនឯកសារ)។ ឬបោះបង់។",
  "photo_ok": "✅ បានរក្សាទុករូបថត។", "photo_bad": "❌ សូមផ្ញើរូបថត (JPG/PNG តិចជាង 3 MB)។",
  "sb_schedule": "🗓 កាលវិភាគខ្ញុំ", "sb_profile": "👤 ព័ត៌មានខ្ញុំ", "sb_register": "📝 បំពេញការចុះឈ្មោះ",
  "reg_intro": "📝 ការចុះឈ្មោះ - {n} ជំហាន។ អ្នកអាចបោះបង់ ហើយបន្តពេលក្រោយបាន។",
  "reg_gender": "1) ភេទ៖", "g_male": "👨 ប្រុស", "g_female": "👩 ស្រី", "g_other": "ផ្សេងៗ",
  "reg_dob": "2) ថ្ងៃខែឆ្នាំកំណើត (ថ្ងៃ/ខែ/ឆ្នាំ) ឧ. 31/05/2005៖", "reg_dob_bad": "❌ សូមសរសេរដូចជា 31/05/2005។",
  "reg_phone": "3) លេខទូរស័ព្ទរបស់អ្នក - ចុចប៊ូតុង ឬវាយបញ្ចូល៖", "reg_share": "📱 ចែករំលែកលេខទូរស័ព្ទ",
  "reg_parent": "4) ឈ្មោះឪពុកម្តាយ / អាណាព្យាបាល៖", "reg_pphone": "5) លេខទូរស័ព្ទឪពុកម្តាយ / អាណាព្យាបាល៖",
  "reg_address": "6) អាសយដ្ឋាន (ភូមិ ឃុំ ស្រុក ខេត្ត)៖",
  "reg_photo": "7) សូមផ្ញើរូបថតមុខច្បាស់ៗ (ជារូបថត)៖", "b_skip_step": "⏭ រំលង",
  "reg_done": "✅ ការចុះឈ្មោះបានបញ្ចប់។ សូមអរគុណ!", "reg_phone_bad": "❌ នេះមិនមែនជាលេខទូរស័ព្ទទេ។",
  "sprof": "👤 <b>{name}</b> ({code})\nថ្នាក់៖ {cls}\nភេទ៖ {g}\nថ្ងៃកំណើត៖ {dob}\nទូរស័ព្ទ៖ {phone}\n"
           "ឪពុកម្តាយ/អាណាព្យាបាល៖ {pn} {pp}\nអាសយដ្ឋាន៖ {addr}\nរូបថត៖ {photo}\n{todo}",
  "sprof_todo": "⚠️ ខ្វះ៖ {x}។ ចុច 📝 បំពេញការចុះឈ្មោះ។", "yes": "✅", "no": "—",
  "boss_late": "🕒 {name} ចុះវត្តមានយឺត {m} នាទី៖ {label}",
  "test_rec": "🧪 TEST MODE - នេះជាកំណត់ត្រាសាកល្បង៖ មិនរាប់ក្នុងរបាយការណ៍ទេ ហើយអ្នកគ្រប់គ្រងអាចលុបបាន។",
  "boss_too_late": "⛔ {name} ព្យាយាមចុះវត្តមានយឺត {m} នាទី (កំណត់ {max}) - ត្រូវបានបិទ៖ {label}",
})


# ---- v3.5 outreach: verify information, events / announcements ----
T["en"].update({
  "b_events": "📅 Events & news",
  "ev_head": "📅 <b>Upcoming school events</b>", "ev_none": "No events in the next 60 days.",
  "ann_head": "📢 <b>Recent announcements</b>",
  "vf_thanks": "✅ Thank you! Your information is confirmed.",
  "vf_ask_fix": "✏️ Please type what is wrong and the correct information (e.g. \"Phone: 012 345 678\"). The admin will fix it.",
  "vf_fix_ok": "📝 Thank you. Your correction was sent to the admin.",
  "vf_not_you": "This message is not for this Telegram account.",
})
T["km"].update({
  "b_events": "📅 ព្រឹត្តិការណ៍ និងព័ត៌មាន",
  "ev_head": "📅 <b>ព្រឹត្តិការណ៍សាលាខាងមុខ</b>", "ev_none": "គ្មានព្រឹត្តិការណ៍ក្នុង ៦០ ថ្ងៃខាងមុខទេ។",
  "ann_head": "📢 <b>សេចក្តីជូនដំណឹងថ្មីៗ</b>",
  "vf_thanks": "✅ សូមអរគុណ! ព័ត៌មានរបស់អ្នកត្រូវបានបញ្ជាក់។",
  "vf_ask_fix": "✏️ សូមសរសេរអ្វីដែលខុស និងព័ត៌មានត្រឹមត្រូវ (ឧ. \"ទូរស័ព្ទ៖ 012 345 678\")។ អ្នកគ្រប់គ្រងនឹងកែតម្រូវ។",
  "vf_fix_ok": "📝 សូមអរគុណ។ ការកែតម្រូវរបស់អ្នកត្រូវបានផ្ញើទៅអ្នកគ្រប់គ្រង។",
  "vf_not_you": "សារនេះមិនមែនសម្រាប់គណនី Telegram នេះទេ។",
})


def tr(lang: str, key: str, **kw) -> str:
    s = T.get(lang, T["en"]).get(key) or T["en"].get(key, key)
    try:
        return s.format(**kw) if kw else s
    except (KeyError, IndexError):
        return s


def all_langs(key: str) -> set[str]:
    return {T["en"].get(key, key), T["km"].get(key, key)}
