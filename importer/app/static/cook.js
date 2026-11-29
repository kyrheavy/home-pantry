const button = document.getElementById("copy");
if (button) {
  button.addEventListener("click", () => {
    const box = document.getElementById("prompt");
    box.focus();
    box.select();
    box.setSelectionRange(0, box.value.length); // iPhone needs this
    // execCommand also works over plain http, where navigator.clipboard does not.
    const copied = document.execCommand("copy");
    button.textContent = copied ? "Copied" : "Select the text above and copy it";
  });
}
