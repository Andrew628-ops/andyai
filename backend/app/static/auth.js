const $ = (selector) => document.querySelector(selector);
export const session = { user: null };
let mode = "login";
let busy = false;
let checking = null;
let revision = 0;
let channel;
try { channel = new BroadcastChannel("andyai.accounts"); } catch { /* Focus checks cover older browsers. */ }

export function apiHeaders() {
  return {
    "Content-Type": "application/json",
    "X-AndyAI-Request": "1",
    ...(session.user ? { "X-AndyAI-User": session.user.id } : {}),
  };
}

function showError(message = "") {
  $("#auth-error").textContent = message;
  $("#auth-error").hidden = !message;
}

function setMode(value) {
  mode = value;
  const signup = mode === "signup";
  $("#auth-title").textContent = signup ? "A fresh start." : "Welcome back.";
  $("#auth-description").textContent = signup ? "Create your account and make room for your ideas." : "Log in and pick up where you left off.";
  $("#auth-name-group").hidden = !signup;
  $("#auth-name").disabled = !signup;
  $("#auth-name").required = signup;
  $("#auth-name").setCustomValidity("");
  $("#auth-password").minLength = signup ? 12 : 1;
  $("#auth-password").autocomplete = signup ? "new-password" : "current-password";
  $("#auth-password").value = "";
  $("#auth-password").type = "password";
  $("#password-toggle").textContent = "Show";
  $("#password-toggle").setAttribute("aria-label", "Show password");
  $("#password-toggle").setAttribute("aria-pressed", "false");
  $("#auth-password-hint").hidden = !signup;
  $("#auth-submit").firstChild.textContent = signup ? "Create account" : "Log in";
  $("#auth-switch-label").textContent = signup ? "Already have an account?" : "New to AndyAI?";
  $("#auth-switch").textContent = signup ? "Log in" : "Create an account";
  showError();
}

function applyUser(user) {
  // Chat saves the previous user's draft before the shared session changes.
  document.dispatchEvent(new CustomEvent("andyai:session", { detail: user }));
  session.user = user;
  $("#auth-screen").hidden = !!user;
  $("#sidebar").hidden = !user;
  $(".main").hidden = !user;
  $("#auth-loading").hidden = true;
  $("#auth-form").hidden = false;
  if (user) {
    $("#profile-name").textContent = user.name;
    $("#profile-email").textContent = user.email;
    $("#profile-email").title = user.email;
    $("#profile-avatar").textContent = user.name.slice(0, 1).toLocaleUpperCase();
    $("#auth-form").reset();
    $("#prompt").focus();
  } else {
    $("#profile-name").textContent = "Your workspace";
    $("#profile-email").textContent = "";
    $("#profile-email").removeAttribute("title");
    $("#profile-avatar").textContent = "Y";
    $("#auth-email").focus();
  }
}

export function requireSignIn(message = "Please log in to continue.") {
  revision++;
  applyUser(null);
  setMode("login");
  showError(message);
}

export async function checkSession() {
  if (busy || checking) return checking;
  const started = revision;
  checking = (async () => {
    try {
      const response = await fetch("/api/auth/me", { cache: "no-store", signal: AbortSignal.timeout(10000) });
      if (!response.ok && response.status !== 401) throw new Error("Server unavailable");
      const user = response.ok ? (await response.json()).user : null;
      if (started !== revision) return;
      if (user?.id !== session.user?.id || !$("#auth-loading").hidden) {
        applyUser(user);
        if (!user) setMode("login");
      }
    } catch {
      if (started !== revision) return;
      // On initial load, leave a usable form with an actionable connection error.
      if (!session.user) {
        applyUser(null);
        showError("Could not reach AndyAI. Make sure the server is running, then try logging in.");
      }
    }
  })().finally(() => { checking = null; });
  return checking;
}

function validationMessage(body) {
  if (typeof body.detail === "string") return body.detail;
  const error = body.detail?.[0];
  if (error?.loc?.includes("password")) return "Use a password with 12–128 characters.";
  if (error?.loc?.includes("name")) return "Enter your name (up to 60 characters).";
  if (error?.loc?.includes("email")) return "Enter a valid email address.";
  return "Please check your details and try again.";
}

export async function initializeAuth() {
  setMode("login");
  $("#auth-switch").addEventListener("click", () => {
    setMode(mode === "login" ? "signup" : "login");
    $(mode === "signup" ? "#auth-name" : "#auth-email").focus();
  });
  $("#password-toggle").addEventListener("click", () => {
    const show = $("#auth-password").type === "password";
    $("#auth-password").type = show ? "text" : "password";
    $("#password-toggle").textContent = show ? "Hide" : "Show";
    $("#password-toggle").setAttribute("aria-label", show ? "Hide password" : "Show password");
    $("#password-toggle").setAttribute("aria-pressed", String(show));
  });
  $("#auth-name").addEventListener("input", () => $("#auth-name").setCustomValidity(""));
  $("#auth-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (busy) return;
    const data = { email: $("#auth-email").value.trim(), password: $("#auth-password").value };
    if (mode === "signup") {
      data.name = $("#auth-name").value.trim();
      if (!data.name) {
        $("#auth-name").setCustomValidity("Enter your name.");
        return $("#auth-name").reportValidity();
      }
    }
    busy = true;
    revision++;
    $("#auth-fields").disabled = true;
    $("#auth-submit").firstChild.textContent = mode === "signup" ? "Creating account…" : "Logging in…";
    showError();
    try {
      const response = await fetch(`/api/auth/${mode}`, {
        method: "POST", headers: apiHeaders(), body: JSON.stringify(data), signal: AbortSignal.timeout(20000),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(validationMessage(body));
      applyUser(body.user);
      channel?.postMessage("changed");
    } catch (error) {
      showError(error instanceof TypeError || error.name === "TimeoutError"
        ? "Could not reach AndyAI. Check your connection and try again." : error.message);
    } finally {
      busy = false;
      $("#auth-fields").disabled = false;
      $("#auth-submit").firstChild.textContent = mode === "signup" ? "Create account" : "Log in";
    }
  });
  $("#logout-button").addEventListener("click", async () => {
    if (busy) return;
    busy = true;
    revision++;
    $("#logout-button").disabled = true;
    document.dispatchEvent(new Event("andyai:logging-out"));
    try {
      const response = await fetch("/api/auth/logout", { method: "POST", headers: apiHeaders(), signal: AbortSignal.timeout(10000) });
      if (!response.ok) throw new Error("Logout failed");
      applyUser(null);
      setMode("login");
      channel?.postMessage("changed");
    } catch {
      document.dispatchEvent(new CustomEvent("andyai:notice", { detail: "Could not log out. Check your connection and try again." }));
    } finally {
      busy = false;
      $("#logout-button").disabled = false;
    }
  });
  channel?.addEventListener("message", () => checkSession());
  window.addEventListener("focus", () => checkSession());
  document.addEventListener("visibilitychange", () => { if (!document.hidden) checkSession(); });
  window.addEventListener("pageshow", (event) => { if (event.persisted) checkSession(); });
  await checkSession();
}
