function createWizardSteps(root) {
  const stepAnimations = new WeakMap();
  let stepOpenRequest = 0;
  async function openStepExclusive(details) {
    if (!details) return;
    const request = ++stepOpenRequest;
    for (const other of root.querySelectorAll("details.step")) {
      if (other === details || !other.open) continue;
      await animateStep(other, false);
      if (request !== stepOpenRequest) return;
    }
    if (request !== stepOpenRequest) return;
    await animateStep(details, true);
  }

  function animateStep(details, open) {
    return new Promise((resolve) => {
      const running = stepAnimations.get(details);
      // Already in the requested state: do not flash the panel by re-running it.
      if (open && details.open && details.dataset.closing !== "1") {
        resolve();
        return;
      }
      if (!open && (!details.open || details.dataset.closing === "1")) {
        if (details.dataset.closing === "1" && running) {
          running.finished.catch(() => {}).then(() => resolve());
        } else {
          resolve();
        }
        return;
      }
      if (running) running.cancel();
      delete details.dataset.closing;
      const body = details.querySelector(":scope > .step-body");
      if (!body || typeof body.animate !== "function") {
        details.open = open;
        resolve();
        return;
      }
      const startHeight = body.getBoundingClientRect().height;
      if (open) {
        details.open = true;
        body.style.overflow = "hidden";
        body.style.height = "";
        body.style.opacity = "";
        const fullHeight = body.scrollHeight;
        const from = startHeight > 0 && startHeight < fullHeight ? startHeight : 0;
        body.style.height = `${from}px`;
        body.style.opacity = from ? "1" : "0";
        const animation = body.animate(
          [
            { height: `${from}px`, opacity: from ? 1 : 0 },
            { height: `${fullHeight}px`, opacity: 1 },
          ],
          { duration: 170, easing: "cubic-bezier(.2, .7, .3, 1)" },
        );
        stepAnimations.set(details, animation);
        animation.onfinish = () => {
          body.style.height = "";
          body.style.opacity = "";
          body.style.overflow = "";
          stepAnimations.delete(details);
          resolve();
        };
        animation.oncancel = () => resolve();
      } else {
        if (!details.open) {
          resolve();
          return;
        }
        const from = startHeight || body.scrollHeight;
        body.style.overflow = "hidden";
        body.style.height = `${from}px`;
        details.dataset.closing = "1";
        const animation = body.animate(
          [
            { height: `${from}px`, opacity: 1 },
            { height: "0px", opacity: 0 },
          ],
          { duration: 140, easing: "cubic-bezier(.4, 0, .7, 1)" },
        );
        stepAnimations.set(details, animation);
        animation.onfinish = () => {
          details.open = false;
          delete details.dataset.closing;
          body.style.height = "";
          body.style.opacity = "";
          body.style.overflow = "";
          stepAnimations.delete(details);
          resolve();
        };
        animation.oncancel = () => resolve();
      }
    });
  }

  return {
    animateStep,
    openStepExclusive,
    showProfileError(message) {
      const error = root.getElementById("tool-error");
      error.textContent = message.items.map((item) => item.message).join("\n");
      error.hidden = false;
      const retry = root.getElementById("tool-next");
      const refresh = root.getElementById("tool-refresh");
      retry.textContent = refresh?.textContent || message.refresh_label;
      retry.disabled = false;
      void openStepExclusive(root.getElementById("step-tool"));
    },
    cancelPendingStep() {
      stepOpenRequest += 1;
    },
  };
}
