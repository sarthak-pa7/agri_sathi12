"""Crop Doctor: sends a leaf photo to Gemini and returns a safe, structured answer."""
import os, json, mimetypes

SYSTEM = """You are a careful crop-health assistant for small and marginal farmers in India.
You look at ONE photo plus the farmer's notes and give PRELIMINARY guidance only.

Hard rules:
- Never guarantee a diagnosis. Use words like "possible" and "may be".
- Never give pesticide, fungicide or fertiliser dosages, mixing ratios or brand names.
- Suggest only low-risk steps (remove badly affected leaves, improve spacing and airflow,
  avoid overhead watering, keep tools clean, isolate affected plants, check soil moisture).
- If the photo is blurry, not a plant, or you are unsure, say so and recommend an expert.
- If symptoms look serious or are spreading, set see_expert to true.
- Write short, simple sentences a farmer can follow.

Reply with JSON only, in exactly this shape:
{
 "plant_visible": true,
 "crop_identified": "string",
 "possible_conditions": [{"name": "string", "confidence": "low|medium|high", "why": "string"}],
 "visible_symptoms": ["string"],
 "preventive_steps": ["string"],
 "safe_next_steps": ["string"],
 "see_expert": true,
 "see_expert_reason": "string"
}
Give at most 3 possible conditions, most likely first."""


def analyze(photo_path, crop, description):
    key = os.getenv("GEMINI_API_KEY", "").strip()
    if not key:
        return {"error": "No Gemini API key set. Add GEMINI_API_KEY to the .env file, restart the app, then press 'Run analysis again'."}
    try:
        from google import genai
        from google.genai import types

        with open(photo_path, "rb") as f:
            data = f.read()
        mime = mimetypes.guess_type(photo_path)[0] or "image/jpeg"
        client = genai.Client(api_key=key)
        prompt = (f"Crop the farmer says this is: {crop}\n"
                  f"Farmer's notes: {description or 'none'}\n"
                  "Look at the photo and answer in the required JSON format.")
        resp = client.models.generate_content(
            model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
            contents=[types.Part.from_bytes(data=data, mime_type=mime), prompt],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM,
                response_mime_type="application/json",
                temperature=0.2,
            ),
        )
        text = (resp.text or "").strip()
        try:
            return json.loads(text)
        except ValueError:
            return {"raw_text": text}
    except Exception as e:  # network, quota, bad key, wrong model name ...
        return {"error": f"Gemini call failed: {type(e).__name__}: {str(e)[:250]}"}
