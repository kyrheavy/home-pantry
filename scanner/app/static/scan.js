(function () {
  const $ = (id) => document.getElementById(id);
  const flow = createFlow();
  let controls = null;
  let starting = false;
  let cameraWanted = false; // the user has started the camera
  let item = null; // what the server said about the code on the card
  let estimate = null; // a date we filled in, still unchanged

  function looking() {
    $("view").classList.toggle("looking", controls !== null);
  }

  function show(section, banner) {
    for (const id of ["scanning", "card", "result"]) $(id).hidden = id !== section;
    $("banner").textContent = banner;
    // No empty black box when there is no picture to show (typed barcodes).
    $("view").hidden = section !== "scanning" && $("frozen").hidden;
  }

  function note(text) {
    $("camera-note").textContent = text;
    $("camera-note").hidden = !text;
  }

  function stopCamera() {
    if (controls) controls.stop();
    controls = null;
    $("start").hidden = false;
    looking();
  }

  // Keep the frame that was read and outline the barcode in it.
  function freeze(points) {
    const video = $("video");
    const canvas = $("frozen");
    if (!video.videoWidth) return;
    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;
    const draw = canvas.getContext("2d");
    draw.drawImage(video, 0, 0);
    const xs = points.map((p) => p.getX());
    const ys = points.map((p) => p.getY());
    if (xs.length) {
      // A 1D read gives the ends of one line across the bars: pad it to a box.
      const length = Math.max(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
      const pad = Math.max(length * 0.22, 20);
      draw.lineWidth = Math.max(canvas.width / 90, 4);
      draw.strokeStyle = "#00e05a";
      draw.strokeRect(
        Math.min(...xs) - pad / 3, Math.min(...ys) - pad,
        Math.max(...xs) - Math.min(...xs) + (pad * 2) / 3, Math.max(...ys) - Math.min(...ys) + pad * 2
      );
    }
    canvas.hidden = false;
    video.hidden = true;
  }

  async function startCamera() {
    if (controls || starting || flow.state !== "scanning") return;
    starting = true;
    note("");
    try {
      const Z = ZXingBrowser;
      const wanted = [Z.BarcodeFormat.UPC_A, Z.BarcodeFormat.UPC_E, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.EAN_13];
      const reader = new Z.BrowserMultiFormatOneDReader(undefined, {
        delayBetweenScanAttempts: 150,
        delayBetweenScanSuccess: 300,
      });
      const started = await reader.decodeFromConstraints(
        { video: { facingMode: "environment", width: { ideal: 1280 }, height: { ideal: 720 } } },
        $("video"),
        (result) => {
          if (!result || document.hidden || !wanted.includes(result.getBarcodeFormat())) return;
          const code = result.getText();
          if (!flow.read(code, Date.now())) return;
          freeze(result.getResultPoints() || []);
          stopCamera();
          if (navigator.vibrate) navigator.vibrate(60);
          lookUp(code);
        }
      );
      cameraWanted = true;
      // The page may have moved on, or been hidden, while the camera opened.
      if (flow.state !== "scanning" || document.hidden) {
        started.stop();
        return;
      }
      controls = started;
      $("start").hidden = true;
      looking();
      const stream = $("video").srcObject;
      if (stream) {
        for (const track of stream.getVideoTracks()) {
          // iOS can end or mute the camera without hiding the page (a call, Siri).
          const lost = () => {
            if ($("video").srcObject !== stream || flow.state !== "scanning") return;
            stopCamera();
            note("The camera stopped. Tap Start camera.");
          };
          track.addEventListener("ended", lost);
          track.addEventListener("mute", lost);
          if (track.readyState === "ended" || track.muted) lost();
        }
      }
    } catch (error) {
      stopCamera();
      note("Camera did not start (" + error.name + "). Allow camera access and use the https address, or type the barcode.");
    } finally {
      starting = false;
    }
  }

  async function request(url, body) {
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), 45000);
    try {
      const reply = await fetch(url, {
        method: body ? "POST" : "GET",
        headers: body ? { "Content-Type": "application/json" } : {},
        body: body ? JSON.stringify(body) : undefined,
        signal: stop.signal,
        cache: "no-store",
      });
      return { code: reply.status, data: await reply.json() };
    } catch (error) {
      return null;
    } finally {
      clearTimeout(timer);
    }
  }

  function fill(select, choices, first, chosen, similar = []) {
    select.replaceChildren(new Option(first, ""));
    const likely = choices.filter((c) => similar.includes(c.id));
    const add = (parent, list) => list.forEach((c) => parent.append(new Option(c.name, String(c.id))));
    if (likely.length) {
      for (const [label, list] of [["Similar", likely], ["All others", choices.filter((c) => !likely.includes(c))]]) {
        const group = document.createElement("optgroup");
        group.label = label;
        add(group, list);
        select.append(group);
      }
    } else {
      add(select, choices);
    }
    select.value = chosen ? String(chosen) : "";
  }

  function setEstimate(date) {
    estimate = date;
    $("expiry").value = date || "";
    $("expiry-label").textContent = date ? "Expiry date (estimate, change if needed)" : "Expiry date (optional)";
  }

  // A date the given number of days from today, in the phone's own time zone.
  function inDays(days) {
    if (!days) return null;
    const date = new Date();
    date.setDate(date.getDate() + days);
    const two = (n) => String(n).padStart(2, "0");
    return date.getFullYear() + "-" + two(date.getMonth() + 1) + "-" + two(date.getDate());
  }

  // Fill the date from a shelf life, unless the user typed their own.
  function suggestDate(days) {
    if ($("expiry").value && $("expiry").value !== estimate) return;
    setEstimate(inDays(days));
  }

  async function lookUp(code) {
    const card = flow.card;
    item = null;
    show("card", "Read " + code);
    $("title").textContent = "Looking up…";
    $("barcode").textContent = "Barcode " + code;
    for (const id of ["stock", "blocked", "similar", "new-fields", "amounts", "actions", "create", "form-error"]) $(id).hidden = true;
    $("wrong").disabled = false;
    const reply = await request("/api/item?barcode=" + encodeURIComponent(code));
    // "Wrong item" may have been tapped while we waited.
    if (flow.card !== card || flow.state !== "card") return;
    if (!reply || reply.code !== 200) {
      flow.startSend();
      finish("failed", (reply && reply.data.message) || "Could not look this up. Nothing was changed.");
      return;
    }
    item = reply.data;
    $("quantity").value = "1";
    $("amounts").hidden = false;
    for (const id of ["add", "use", "create"]) $(id).disabled = false;
    $("quantity-label").textContent = item.known ? "Quantity (" + item.product.unit + ")" : "Quantity";
    if (item.known) {
      $("title").textContent = item.product.name;
      $("stock-count").textContent = item.product.stock;
      $("stock-unit").textContent = item.product.unit + " in stock";
      $("stock").hidden = false;
      if (item.product.blocked) {
        $("blocked").textContent = item.product.blocked;
        $("blocked").hidden = false;
        $("amounts").hidden = true;
        $("banner").textContent = "Use Grocy for this one";
        return;
      }
      $("actions").hidden = false;
      setEstimate(inDays(item.days));
      $("banner").textContent = "Is this the item?";
    } else {
      $("title").textContent = "New barcode";
      fill($("product"), item.products, "New product", item.suggested_id, item.similar);
      $("similar").hidden = !item.similar.length || item.suggested_id !== null;
      fill($("location"), item.locations, "Choose a location");
      fill($("unit"), item.units, "Choose a unit");
      $("name").value = item.name;
      $("days").value = "";
      setEstimate(null);
      productChosen();
      $("brand-new").hidden = $("product").value !== "";
      $("new-fields").hidden = false;
      $("create").hidden = false;
      $("banner").textContent = "Check the details";
    }
  }

  function formError(text) {
    $("form-error").textContent = text;
    $("form-error").hidden = !text;
  }

  function finish(status, message) {
    flow.done();
    show("result", { ok: "Done", failed: "Not done", unknown: "Check Grocy" }[status]);
    $("result-text").className = "message " + status;
    $("result-text").textContent = message;
    if (navigator.vibrate) navigator.vibrate(status === "ok" ? 60 : [80, 60, 80]);
  }

  async function send(url, extra) {
    const quantity = Number($("quantity").value.trim().replace(",", "."));
    if (!(quantity > 0)) return formError("Enter a quantity above 0.");
    const token = flow.startSend();
    if (!token) return;
    formError("");
    const buttons = ["add", "use", "create", "wrong", "less", "more", "no-expiry"].map($);
    buttons.forEach((b) => (b.disabled = true));
    $("banner").textContent = "Sending…";
    const reply = await request(url, {
      token, barcode: flow.code, quantity, expiry: $("expiry").value || null, ...extra,
    });
    buttons.forEach((b) => (b.disabled = false));
    if (reply && reply.code === 400) {
      flow.back(); // nothing was written: let the user correct the form
      $("banner").textContent = "Check the details";
      return formError(reply.data.message);
    }
    if (reply && ["ok", "failed", "unknown"].includes(reply.data.status)) {
      finish(reply.data.status, reply.data.message);
    } else {
      finish("unknown", "No clear answer. Unknown, check Grocy.");
    }
  }

  function resume() {
    if (flow.state === "sending") return;
    flow.next(Date.now());
    item = null;
    $("frozen").hidden = true;
    $("video").hidden = false;
    show("scanning", "Point at one barcode");
    if (cameraWanted) startCamera();
  }

  const number = (id) => ($(id).value === "" ? null : Number($(id).value));

  function productChosen() {
    const chosen = item && !item.known && item.products.find((p) => String(p.id) === $("product").value);
    if (chosen) suggestDate(chosen.days);
    else suggestDate(Number($("days").value) || 0);
  }

  function step(by) {
    const now = Number($("quantity").value.trim().replace(",", ".")) || 0;
    $("quantity").value = String(Math.max(1, Math.round((now + by) * 1000) / 1000));
  }
  $("less").addEventListener("click", () => step(-1));
  $("more").addEventListener("click", () => step(1));
  $("no-expiry").addEventListener("click", () => {
    estimate = null;
    $("expiry").value = "";
    $("expiry-label").textContent = "Expiry date (blank means never)";
  });

  $("start").addEventListener("click", startCamera);
  $("typed").addEventListener("submit", (event) => {
    event.preventDefault();
    const code = $("code").value.replace(/\s/g, "");
    if (!code || !flow.read(code)) return;
    $("code").value = "";
    $("video").hidden = true;
    stopCamera();
    lookUp(code);
  });
  $("add").addEventListener("click", () => send("/api/act", { action: "add" }));
  $("use").addEventListener("click", () => send("/api/act", { action: "use" }));
  $("create").addEventListener("click", () => {
    const existing = number("product");
    const days = $("days").value.trim();
    if (existing === null && days && !(/^\d{1,5}$/.test(days) && Number(days) <= 36500)) {
      return formError("Days must be a whole number up to 36500.");
    }
    send("/api/create", {
      product_id: existing,
      name: $("name").value,
      location_id: number("location"),
      unit_id: number("unit"),
      default_days: existing === null && days ? Number(days) : null,
    });
  });
  $("product").addEventListener("change", () => {
    $("brand-new").hidden = $("product").value !== "";
    productChosen();
  });
  $("days").addEventListener("input", () => {
    suggestDate(/^\d{1,5}$/.test($("days").value) ? Number($("days").value) : 0);
  });
  $("expiry").addEventListener("input", () => {
    if ($("expiry").value !== estimate) $("expiry-label").textContent = "Expiry date (optional)";
  });
  $("wrong").addEventListener("click", resume);
  $("next").addEventListener("click", resume);
  // iOS drops the camera when the phone locks or the app goes to the background.
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) stopCamera();
    else if (cameraWanted) startCamera(); // does nothing unless scanning
  });
})();
