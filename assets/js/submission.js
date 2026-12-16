(function() {
  "use strict";

  const form = document.getElementById("suggestionForm") || document.getElementById("clipSuggestionForm");
  if (!form) return;

  const isClip = form.id === "clipSuggestionForm";
  const siteEmail = form.dataset.siteEmail || (window.LINDY_CONFIG && window.LINDY_CONFIG.siteEmail) || "lindycollectionsite@gmail.com";
  const githubRepo = form.dataset.githubRepo || (window.LINDY_CONFIG && window.LINDY_CONFIG.githubRepo) || "lindycollection/www.lindycollection.com";
  const CONTRIBUTOR_STORAGE_KEY = "lindy_contributor_name";

  // 1. Contributor Name Persistence (localStorage)
  const contributorInput = document.getElementById("contributorName");
  if (contributorInput) {
    try {
      const savedName = window.localStorage.getItem(CONTRIBUTOR_STORAGE_KEY);
      if (savedName && !contributorInput.value.trim()) contributorInput.value = savedName;
      contributorInput.addEventListener("change", function() {
        const val = this.value.trim();
        if (val) window.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, val);
      });
    } catch (e) {}
  }

  // 2. Submission Tabs, CC-BY-NC-SA 4.0 License Toggle & Alert Helpers
  const tabEmailBtn = document.getElementById("tabEmailBtn");
  const tabGithubBtn = document.getElementById("tabGithubBtn");
  const panelEmail = document.getElementById("panelEmail");
  const panelGithub = document.getElementById("panelGithub");

  function setTab(isEmail) {
    if (!tabEmailBtn) return;
    tabEmailBtn.classList.toggle("active", isEmail);
    tabEmailBtn.setAttribute("aria-selected", isEmail);
    tabGithubBtn.classList.toggle("active", !isEmail);
    tabGithubBtn.setAttribute("aria-selected", !isEmail);
    panelEmail.classList.toggle("active", isEmail);
    panelGithub.classList.toggle("active", !isEmail);
  }
  if (tabEmailBtn && tabGithubBtn) {
    tabEmailBtn.onclick = () => setTab(true);
    tabGithubBtn.onclick = () => setTab(false);
  }

  const ccLicense = document.getElementById("ccLicense");
  const licenseBox = document.getElementById("licenseBox");
  const licenseWarning = document.getElementById("licenseWarning");
  const actionButtons = [
    document.getElementById("btnEmailClient"),
    document.getElementById("btnGmailWeb"),
    document.getElementById("btnCopyTemplate"),
    document.getElementById("btnGithubIssue")
  ].filter(Boolean);

  function updateLicense() {
    const agreed = !!(ccLicense && ccLicense.checked);
    if (licenseBox) licenseBox.classList.toggle("agreed", agreed);
    if (licenseWarning && agreed) licenseWarning.style.display = "none";
    actionButtons.forEach(btn => { btn.disabled = !agreed; });
  }
  if (ccLicense) {
    ccLicense.onchange = updateLicense;
    updateLicense();
  }

  const statusAlert = document.getElementById("statusAlert");
  function showAlert(msg, type) {
    if (!statusAlert) return;
    statusAlert.className = "submission-alert submission-alert-" + type;
    statusAlert.textContent = msg;
    statusAlert.style.display = "block";
    statusAlert.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }
  function hideAlert() {
    if (statusAlert) statusAlert.style.display = "none";
  }

  if (isClip && window.LindyClipFormAdapter && typeof window.LindyClipFormAdapter.onHideAlert === "function") {
    window.LindyClipFormAdapter.onHideAlert(hideAlert);
  }

  // 3. Page Content Form (/suggest-changes/) Target Page Prefill
  if (!isClip) {
    function prefillChangeTargetPage() {
      const params = new URLSearchParams(window.location.search);
      let page = params.get("page") || params.get("targetPage") || params.get("target_page") || params.get("ref");
      if (!page && document.referrer) {
        try {
          const ref = new URL(document.referrer);
          if (ref.origin === window.location.origin) {
            page = ref.searchParams.get("page") || (!ref.pathname.includes("/suggest-") ? ref.pathname : "");
          }
        } catch (e) {}
      }
      if (!page) return;
      const decoded = decodeURIComponent(page).trim();
      const targetInput = document.getElementById("targetPage");
      if (targetInput && !targetInput.value.trim()) {
        targetInput.value = decoded;
        targetInput.classList.remove("has-error");
        const err = document.getElementById("err-targetPage");
        if (err) err.style.display = "none";
      }
      const switchLink = document.getElementById("linkSwitchToClip") || document.getElementById("linkSwitchToChange");
      if (switchLink) {
        const base = switchLink.getAttribute("href").split("?")[0];
        switchLink.setAttribute("href", base + "?page=" + encodeURIComponent(decoded));
      }
    }
    prefillChangeTargetPage();
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", prefillChangeTargetPage);
    }
  }

  // 4. Validation & Payload Formatting
  function validate() {
    let valid = true;
    let fieldFailed = false;
    let customAlertMessage = "";
    form.querySelectorAll(".submission-input, .submission-textarea, .submission-select").forEach(el => el.classList.remove("has-error"));
    form.querySelectorAll(".field-error-msg").forEach(el => { el.style.display = "none"; });

    function failField(el, errId, customMsg) {
      if (el) el.classList.add("has-error");
      const err = document.getElementById(errId);
      if (err) {
        if (customMsg) err.textContent = customMsg;
        err.style.display = "block";
      }
      fieldFailed = true;
      valid = false;
    }

    function checkRequired(id) {
      const el = document.getElementById(id);
      if (el && !el.value.trim()) failField(el, "err-" + id);
    }

    checkRequired("contributorName");

    if (!isClip) {
      checkRequired("targetPage");
      checkRequired("summary");
      checkRequired("markdownContent");
    } else if (window.LindyClipFormAdapter) {
      const res = window.LindyClipFormAdapter.validate(failField);
      if (!res.ok) {
        valid = false;
        customAlertMessage = res.alertMessage || "";
      }
    }

    if (ccLicense && !ccLicense.checked) {
      if (licenseWarning) licenseWarning.style.display = "block";
      valid = false;
    }

    if (!valid) {
      let alertMsg = "Please check the highlighted fields above and accept the CC-BY-NC-SA 4.0 license agreement.";
      if (customAlertMessage && fieldFailed) {
        alertMsg = customAlertMessage + "\n\nAlso check the highlighted required fields above.";
      } else if (customAlertMessage) {
        alertMsg = customAlertMessage;
      }
      showAlert(alertMsg, "warning");
    } else {
      hideAlert();
    }
    return valid;
  }

  function formatSubmission() {
    const ts = new Date().toISOString();
    const contributor = (document.getElementById("contributorName") || {}).value?.trim() || "";
    if (contributor) {
      try { window.localStorage.setItem(CONTRIBUTOR_STORAGE_KEY, contributor); } catch (e) {}
    }

    let spec;
    if (!isClip) {
      const targetPage = (document.getElementById("targetPage") || {}).value?.trim() || "";
      const summary = (document.getElementById("summary") || {}).value?.trim() || "";
      const content = (document.getElementById("markdownContent") || {}).value?.trim() || "";
      spec = {
        summary,
        labels: "content-suggestion,page-content",
        metaLines: [
          "Submission-Type: page-content",
          "Contributor-Name: " + contributor,
          "Target-Page: " + targetPage,
          "Summary: " + summary
        ],
        content,
        segmentsJsonStr: ""
      };
    } else {
      spec = window.LindyClipFormAdapter.buildSubmission(contributor);
    }

    const payloadLines = [
      "Please send this message as-is. Do not alter the section markers below.",
      "",
      "---LICENSE AGREEMENT---",
      "I hereby license my submission under the Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC-BY-NC-SA 4.0) license and confirm I have the legal right to submit this content.",
      "License-Identifier: CC-BY-NC-SA-4.0",
      "Agreed: YES",
      "Timestamp: " + ts,
      "",
      "---METADATA---",
      spec.metaLines.join("\n"),
      "",
      "---SUGGESTED CONTENT---",
      spec.content
    ];
    if (spec.segmentsJsonStr) {
      payloadLines.push("", "---SEGMENTS JSON---", spec.segmentsJsonStr);
    }
    payloadLines.push("---END SUBMISSION---");

    return { summary: spec.summary, payload: payloadLines.join("\n"), labels: spec.labels };
  }

  // 5. Copy & Submission Action Handlers
  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) return navigator.clipboard.writeText(text);
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
    return Promise.resolve();
  }

  function showManual(subject, payload) {
    const subEl = document.getElementById("manualSubject");
    const prevEl = document.getElementById("payloadPreview");
    const instEl = document.getElementById("manualInstructions");
    if (subEl) subEl.textContent = subject;
    if (prevEl) prevEl.textContent = payload;
    if (instEl) {
      instEl.style.display = "block";
      instEl.scrollIntoView({ behavior: "smooth", block: "nearest" });
    }
  }

  function handleAction(callback) {
    return function(e) {
      e.preventDefault();
      if (!validate()) return;
      const data = formatSubmission();
      callback(data, `[Site Suggestion] ${data.summary}`);
    };
  }

  const btnEmail = document.getElementById("btnEmailClient");
  if (btnEmail) {
    btnEmail.onclick = handleAction(({ payload }, subject) => {
      const mailto = `mailto:${encodeURIComponent(siteEmail)}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}`;
      if (mailto.length > 1950) {
        copyText(payload).then(() => {
          showAlert("Your submission exceeds email link limits (1,950 characters). The template has been copied to your clipboard!\n\nWhen your email app opens, paste (Ctrl+V / Cmd+V) into the message body.", "warning");
        });
        showManual(subject, payload);
        window.location.href = `mailto:${encodeURIComponent(siteEmail)}?subject=${encodeURIComponent(subject)}`;
      } else {
        window.location.href = mailto;
      }
    });
  }

  const btnGmail = document.getElementById("btnGmailWeb");
  if (btnGmail) {
    btnGmail.onclick = handleAction(({ payload }, subject) => {
      const gmailUrl = `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(siteEmail)}&su=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}`;
      if (gmailUrl.length > 7500) {
        copyText(payload).then(() => {
          showAlert("Your submission payload exceeds browser URL limits. The full template has been copied to your clipboard!\n\nWhen Gmail opens, paste (Ctrl+V / Cmd+V) into the message body.", "warning");
        });
        showManual(subject, payload);
        window.open(`https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(siteEmail)}&su=${encodeURIComponent(subject)}`, "_blank", "noopener,noreferrer");
      } else {
        window.open(gmailUrl, "_blank", "noopener,noreferrer");
      }
    });
  }

  const btnCopy = document.getElementById("btnCopyTemplate");
  if (btnCopy) {
    btnCopy.onclick = handleAction(({ payload }, subject) => {
      showManual(subject, payload);
      copyText(payload).then(() => {
        showAlert("Submission template successfully copied to your clipboard!", "success");
      }).catch(() => {
        showAlert("Submission template generated below — copy and paste it manually.", "info");
      });
    });
  }

  const btnGithub = document.getElementById("btnGithubIssue");
  if (btnGithub) {
    btnGithub.onclick = handleAction(({ payload, labels }, subject) => {
      const ghUrl = `https://github.com/${githubRepo}/issues/new?title=${encodeURIComponent(subject)}&body=${encodeURIComponent(payload)}&labels=${encodeURIComponent(labels)}`;
      if (ghUrl.length > 7500) {
        copyText(payload).then(() => {
          showAlert("Your segment payload exceeds browser URL length limits. The full submission template has been copied to your clipboard!\n\nPaste (Ctrl+V / Cmd+V) into the GitHub Issue description box that just opened.", "warning");
        });
        showManual(subject, payload);
        window.open(`https://github.com/${githubRepo}/issues/new?title=${encodeURIComponent(subject)}&labels=${encodeURIComponent(labels)}`, "_blank", "noopener,noreferrer");
      } else {
        window.open(ghUrl, "_blank", "noopener,noreferrer");
      }
    });
  }

  form.querySelectorAll(".submission-input, .submission-textarea, .submission-select").forEach(input => {
    input.addEventListener("input", function() {
      if (this.value.trim()) {
        this.classList.remove("has-error");
        const err = document.getElementById("err-" + this.id);
        if (err) err.style.display = "none";
      }
    });
  });
})();
