// Feedback page: one form, purpose chosen from a list. Also the DPDP route for privacy/deletion requests.
import { h, api } from "./lib.js";
import { track } from "./events.js";

const PURPOSES = [
  ["analysis_wrong", "Something's wrong with my analysis"],
  ["feature_request", "I'd like a new analysis or view"],
  ["payment", "Coupon or payment issue"],
  ["complaint", "Complaint"],
  ["privacy", "Delete my data / privacy request"],
  ["other", "Other / just saying hi"],
];

export function feedbackPage(app, params, mountTurnstile) {
  track("feedback_opened");
  const st = { token: null };
  const sel = h("select", { "aria-label": "What is this about?" }, PURPOSES.map(([v, l]) => h("option", { value: v }, l)));
  if (params.get("purpose")) sel.value = params.get("purpose");
  const job = params.get("job"), section = params.get("section");
  const msg = h("textarea", { rows: 6, maxlength: 4000, "aria-label": "Your message",
    placeholder: "Tell us what happened or what you'd like to see. For a wrong analysis, the game and score help us find it." });
  const email = h("input", { type: "email", maxlength: 200, "aria-label": "Email (optional)", placeholder: "you@example.com (optional)" });
  const hint = h("div", { class: "hint" }, "");
  const privacyNote = h("div", { class: "note hidden" },
    "Videos are deleted within 24 hours and results within 72 hours automatically. Tell us which upload (the link to your report, " +
    "or the date and time) and we'll remove anything left, including messages you sent us. We reply by email, so add yours below.");
  const showPurpose = () => privacyNote.classList.toggle("hidden", sel.value !== "privacy");
  sel.onchange = showPurpose; showPurpose();
  const err = h("div", { class: "err hidden", role: "alert" });
  const send = h("button", { class: "btn btn-primary btn-lg", type: "button" }, "Send");
  const ts = h("div", { class: "ts" });
  const form = h("section", { class: "card col" },
    h("h1", {}, "Feedback"),
    h("p", { class: "muted" }, "Problems, ideas for new analysis, payment issues or a request to delete your data: it all comes here and a person reads it."),
    h("label", { class: "col" }, h("span", { class: "small" }, "What is this about?"), sel),
    privacyNote,
    job ? h("div", { class: "faint small mono" }, `About report ${job}${section ? ` · ${section}` : ""}`) : null,
    h("label", { class: "col" }, h("span", { class: "small" }, "Message"), msg),
    h("label", { class: "col" }, h("span", { class: "small" }, "Email, only if you want a reply"), email,
      h("span", { class: "faint small" }, "Used only to reply to this message. Kept up to 180 days, then deleted.")),
    ts, err, send, hint);
  send.onclick = async () => {
    err.classList.add("hidden");
    if (msg.value.trim().length < 3) { err.textContent = "Please write a few words."; err.classList.remove("hidden"); return; }
    if (sel.value === "privacy" && !email.value.trim()) { err.textContent = "Add your email so we can confirm the deletion."; err.classList.remove("hidden"); return; }
    send.disabled = true;
    try {
      await api("/feedback", { method: "POST", body: { purpose: sel.value, message: msg.value.trim(), email: email.value.trim() || null,
        job_id: job || null, section: section || null, turnstile_token: st.token,
        context: { page: document.referrer ? "report" : "direct", mobile: matchMedia("(pointer:coarse)").matches } } });
      form.replaceChildren(h("h1", {}, "Thank you"), h("p", { class: "muted" },
        email.value.trim() ? "We've got your message and will reply by email." : "We've got your message."),
        h("a", { class: "btn", href: job ? `#/job/${job}` : "#/" }, job ? "Back to the report" : "Analyse a match"));
    } catch (e) {
      err.textContent = e.message; err.classList.remove("hidden"); send.disabled = false;
    }
  };
  app.replaceChildren(form);
  mountTurnstile(ts, (t) => { st.token = t; });
}
