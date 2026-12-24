# src/tools/reminder_tools.py
"""
AgriSathi AI Reminder Tools for LiveKit Voice Agent
---------------------------------------------------
Callable tools that allow farmers to create, list, reschedule, and cancel
automated phone callback reminders directly via natural voice.
"""

import logging
from typing import Optional
from datetime import datetime, timedelta
import zoneinfo

from livekit.agents import RunContext, function_tool
from src.config import Config
from src.reminders.reminder_service import reminder_service
from src.reminders.reminder_intents import reminder_intent_parser

logger = logging.getLogger("agrisathi.tools.reminders")


@function_tool()
async def schedule_farmer_reminder(
    context: RunContext,
    task: str,
    time_or_delay: str,
    repeat: str = "none",
    occurrences: Optional[int] = None,
) -> str:
    """
    Schedules an automated voice callback reminder for the caller.
    AgriSathi will automatically call the farmer's phone number at the requested time.

    Args:
        task: What the farmer needs to do (e.g., 'water tomato crops', 'apply urea fertilizer').
        time_or_delay: When to call (e.g., 'in 5 minutes', 'tomorrow at 7 AM', 'every day at 9 AM', 'every Monday').
        repeat: Repeat frequency: 'none' (one-time), 'daily', or 'weekly'. Default is 'none'.
        occurrences: Optional number of times to repeat (e.g., 5 for 'next 5 days').
    """
    current_phone = context.session.userdata.get("phone", "")
    language = context.session.userdata.get("language", "hindi")
    logger.info(f"[Tool: schedule_farmer_reminder] Phone: {current_phone} | Task: {task} | Time: {time_or_delay}")

    # Explicitly require a real reason / task before scheduling
    if not task or reminder_intent_parser._is_generic_task(task):
        time_hint = ""
        parsed_time = reminder_intent_parser.parse(f"remind me {time_or_delay}", language=language)
        if parsed_time.get("scheduled_at"):
            try:
                dt_tmp = reminder_service.parse_datetime(parsed_time["scheduled_at"])
                time_hint = dt_tmp.strftime("%I:%M %p, %d %B")
            except Exception:
                pass

        if language == "hindi":
            time_part = f"{time_hint} के लिए " if time_hint else ""
            return f"मैंने {time_part}आपका रिमाइंडर सेट कर दिया है। कृपया इस रिमाइंडर का कारण या काम बताएँ—मैं आपको किस बारे में याद दिलाऊँ?"
        elif language == "kannada":
            time_part = f"{time_hint} ಕ್ಕೆ " if time_hint else ""
            return f"ನಾನು {time_part}ನಿಮ್ಮ ಜ್ಞಾಪನೆಯನ್ನು ಹೊಂದಿಸಿದ್ದೇನೆ. ಈ ಜ್ಞಾಪನೆಯ ಕಾರಣ ಅಥವಾ ಕೆಲಸವೇನು ಎಂದು ತಿಳಿಸಿ?"
        else:
            time_part = f"for {time_hint} " if time_hint else ""
            return f"I have set your reminder {time_part}. What is the reason or purpose for this reminder? What should I remind you about?"

    parsed = reminder_intent_parser.parse(f"remind me to {task} {time_or_delay}", language=language)

    if parsed.get("needs_clarification") or not parsed.get("scheduled_at"):
        clarify = parsed.get("clarification_question")
        if not clarify:
            clarify = "At what exact time would you like me to call you?" if language != "hindi" else "आप किस समय कॉल रिमाइंडर चाहते हैं?"
        return clarify

    try:
        repeat_type = parsed.get("repeat_type") or repeat
        occ = parsed.get("remaining_occurrences") or occurrences
        sched_dt = parsed.get("scheduled_at")

        reminder = reminder_service.create_reminder(
            phone_number=current_phone,
            task_description=task or parsed.get("task_description", "Farming task"),
            scheduled_at=sched_dt,
            repeat_type=repeat_type,
            repeat_interval=parsed.get("repeat_interval", 1),
            remaining_occurrences=occ,
            language=language,
        )

        dt_obj = reminder_service.parse_datetime(reminder.next_call_at)
        time_display = dt_obj.strftime("%I:%M %p, %d %B")

        # Auto cut the call after delivering the confirmation & thank you message
        import asyncio
        from src.utils.telephony import hangup_call
        room_obj = getattr(context.session, "room", None)
        room_name = getattr(room_obj, "name", "") if room_obj else ""
        if room_name:
            async def _auto_cut_call():
                await asyncio.sleep(6.5)
                logger.info(f"[Auto Cut Call] Scheduled call confirmed. Hanging up room: {room_name}")
                await hangup_call(room_name)
            asyncio.create_task(_auto_cut_call())

        if language == "hindi":
            return f"मैंने आपका रिमाइंडर सेट कर दिया है। आपका कॉल {time_display} पर '{reminder.task_description}' याद दिलाने के लिए शेड्यूल कर दिया गया है। एग्री-साथी से संपर्क करने के लिए धन्यवाद, आपका दिन शुभ हो!"
        elif language == "kannada":
            return f"ನಾನು ನಿಮ್ಮ ಜ್ಞಾಪನೆಯನ್ನು ಹೊಂದಿಸಿದ್ದೇನೆ. ನಿಮ್ಮ ಕರೆಯನ್ನು {time_display} ಕ್ಕೆ '{reminder.task_description}' ನೆನಪಿಸಲು ನಿಗದಿಪಡಿಸಲಾಗಿದೆ. ಅಗ್ರಿಸಾಥಿ ಬಳಸಿದ್ದಕ್ಕಾಗಿ ಧನ್ಯವಾದಗಳು, ನಿಮ್ಮ ದಿನ ಶುಭವಾಗಿರಲಿ!"
        else:
            return f"I have set your reminder. Your call has been scheduled for {time_display} to remind you to '{reminder.task_description}'. Thank you for using AgriSathi, have a wonderful day!"

    except Exception as e:
        logger.error(f"[Tool: schedule_farmer_reminder Error] {e}")
        return f"Error scheduling reminder: {e}"


@function_tool()
async def list_farmer_reminders(context: RunContext, active_only: bool = True) -> str:
    """
    Lists scheduled reminders for the caller.
    Use when the farmer asks 'What reminders do I have?', 'Show my reminders', or 'Mere kaunse reminder hain?'.

    Args:
        active_only: Whether to return only active/pending reminders (default True).
    """
    current_phone = context.session.userdata.get("phone", "")
    language = context.session.userdata.get("language", "hindi")
    logger.info(f"[Tool: list_farmer_reminders] Phone: {current_phone}")

    reminders = reminder_service.list_reminders(phone=current_phone, active_only=active_only)
    if not reminders:
        return "आपके पास अभी कोई एक्टिव रिमाइंडर नहीं है।" if language == "hindi" else "You do not have any active reminders right now."

    items = []
    for r in reminders:
        dt = reminder_service.parse_datetime(r.next_call_at)
        time_str = dt.strftime("%d %b, %I:%M %p")
        rep = f" (Repeats: {r.repeat_type})" if r.repeat_type != "none" else ""
        items.append(f"• {r.task_description} at {time_str}{rep}")

    res_str = "\n".join(items)
    if language == "hindi":
        return f"आपके सक्रिय रिमाइंडर:\n{res_str}"
    else:
        return f"Here are your active reminders:\n{res_str}"


@function_tool()
async def cancel_farmer_reminder(context: RunContext, task_keyword: str) -> str:
    """
    Cancels an existing reminder matching the task keyword.
    Use when the farmer asks 'Cancel my watering reminder', 'Stop calling me about fertilizer', etc.

    Args:
        task_keyword: Keyword for the task to cancel (e.g., 'watering', 'fertilizer', 'paani').
    """
    current_phone = context.session.userdata.get("phone", "")
    language = context.session.userdata.get("language", "hindi")
    logger.info(f"[Tool: cancel_farmer_reminder] Phone: {current_phone} | Keyword: {task_keyword}")

    matches = reminder_service.find_matching_reminders(phone=current_phone, keyword=task_keyword)

    if not matches:
        return f"मुझे '{task_keyword}' से जुड़ा कोई एक्टिव रिमाइंडर नहीं मिला।" if language == "hindi" else f"I could not find an active reminder matching '{task_keyword}'."

    if len(matches) > 1:
        # Disambiguate
        match_desc = ", ".join([f"#{m.id} ({m.task_description} at {m.next_call_at})" for m in matches])
        if language == "hindi":
            return f"मुझे एक से ज़्यादा रिमाइंडर मिले: {match_desc}। आप कौन सा रद्द करना चाहते हैं?"
        else:
            return f"I found multiple reminders: {match_desc}. Which one would you like to cancel?"

    to_cancel = matches[0]
    success = reminder_service.cancel_reminder(to_cancel.id, phone=current_phone)
    if success:
        return f"आपका रिमाइंडर '{to_cancel.task_description}' रद्द कर दिया गया है।" if language == "hindi" else f"Your reminder '{to_cancel.task_description}' has been cancelled."
    else:
        return "रिमाइंडर रद्द करने में समस्या आई।" if language == "hindi" else "Failed to cancel reminder."
