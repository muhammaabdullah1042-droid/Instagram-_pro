const form = document.getElementById("inspect-form");
const input = document.getElementById("url");
const button = document.getElementById("fetch-btn");
const statusBox = document.getElementById("status");
const result = document.getElementById("result");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const url = input.value.trim();
  if (!url) return;

  button.disabled = true;
  button.innerHTML = "<span>Checking media...</span>";
  statusBox.textContent = "Fetching available public post information…";
  result.classList.add("hidden");

  try {
    const body = new FormData();
    body.append("url", url);
    const response = await fetch("/api/inspect", { method: "POST", body });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Could not inspect this link.");

    document.getElementById("post-title").textContent = data.title || "Instagram post";
    document.getElementById("description").textContent = data.description || "No caption or description was provided.";
    document.getElementById("media-count").textContent = `${data.media_count} item${data.media_count === 1 ? "" : "s"}`;
    document.getElementById("download-url").value = data.url;

    const image = document.getElementById("thumbnail");
    if (data.thumbnail) {
      image.src = data.thumbnail;
      image.style.display = "block";
    } else {
      image.removeAttribute("src");
      image.style.display = "none";
    }

    const profileRow = document.getElementById("profile-row");
    if (data.profile_picture || data.uploader || data.uploader_id) {
      profileRow.classList.remove("hidden");
      document.getElementById("username").textContent = data.uploader || "Uploader information";
      document.getElementById("user-id").textContent = data.uploader_id ? `@${data.uploader_id}` : "";
      const avatar = document.getElementById("profile-picture");
      if (data.profile_picture) {
        avatar.src = data.profile_picture;
        avatar.style.display = "block";
      } else {
        avatar.style.display = "none";
      }
    } else {
      profileRow.classList.add("hidden");
    }

    const qualitySelect = document.getElementById("quality-select");
    qualitySelect.innerHTML = "";
    const bestOption = document.createElement("option");
    bestOption.value = "";
    bestOption.textContent = "Best available quality";
    qualitySelect.appendChild(bestOption);
    (data.formats || []).forEach((format) => {
      const option = document.createElement("option");
      option.value = format.format_id;
      option.textContent = format.label;
      qualitySelect.appendChild(option);
    });
    if (!data.formats || data.formats.length === 0) {
      bestOption.textContent = "Original / best available";
    }

    const items = document.getElementById("items");
    items.textContent = data.media_count > 1
      ? `${data.media_count} carousel items detected. The download may be delivered as a ZIP archive.`
      : "One media item detected.";
    result.classList.remove("hidden");
    statusBox.textContent = "";
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    statusBox.textContent = error.message;
  } finally {
    button.disabled = false;
    button.innerHTML = "<span>Fetch media</span><b>→</b>";
  }
});


// Copy title or complete caption/description with a single tap.
document.querySelectorAll("[data-copy]").forEach((copyButton) => {
  copyButton.addEventListener("click", async () => {
    const target = document.getElementById(copyButton.dataset.copy);
    const text = target ? target.textContent.trim() : "";
    const status = document.getElementById("copy-status");
    if (!text) {
      status.textContent = "There is no text available to copy.";
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      status.textContent = copyButton.dataset.copy === "post-title"
        ? "Title copied."
        : "Description copied.";
    } catch {
      // Fallback for browsers where Clipboard API is unavailable.
      const helper = document.createElement("textarea");
      helper.value = text;
      helper.style.position = "fixed";
      helper.style.opacity = "0";
      document.body.appendChild(helper);
      helper.select();
      const ok = document.execCommand("copy");
      helper.remove();
      status.textContent = ok ? "Copied." : "Copy was blocked by this browser.";
    }
  });
});
        
