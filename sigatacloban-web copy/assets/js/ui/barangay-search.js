import { searchBarangays } from "../utils/barangay-sort.js?v=2026-12-15-10-40";

export function attachBarangaySearch({
  input,
  results,
  barangays,
  onSelect,
  searchExtra,
  limit = 8,
  onError,
}) {
  let debounceTimer;
  let requestController;
  let activeIndex = -1;
  let currentSearchResults = [];
  let outsidePointerListenerAttached = false;
  const searchContainer = results.parentElement;

  const close = () => {
    clearTimeout(debounceTimer);
    requestController?.abort();
    if (outsidePointerListenerAttached) {
      document.removeEventListener("pointerdown", closeOnOutsidePointer);
      outsidePointerListenerAttached = false;
    }
    results.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
    activeIndex = -1;
  };
  const closeOnOutsidePointer = (event) => {
    if (searchContainer && !searchContainer.contains(event.target)) close();
  };

  const select = (item) => {
    close();
    onSelect(item);
  };

  const paint = (items, message) => {
    currentSearchResults = items;
    results.replaceChildren();
    activeIndex = -1;
    if (!items.length) {
      const empty = document.createElement("span");
      empty.className = "search-loading";
      empty.textContent = message || "No matching barangay";
      results.append(empty);
      return;
    }

    items.forEach((item, index) => {
      const option = document.createElement("button");
      option.id = `barangay-search-option-${index}`;
      option.dataset.index = String(index);
      option.type = "button";
      option.className = "barangay-search-suggestion";
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      const location = String(item.name ?? "").trim();
      const [primaryName, ...addressParts] = location.split(",");
      const name = document.createElement("span");
      name.className = "barangay-search-suggestion-name";
      name.textContent = primaryName.trim() || location;
      const address = document.createElement("small");
      address.className = "barangay-search-suggestion-address";
      address.textContent = String(
        item.displayName
        ?? item.display_name
        ?? item.address
        ?? addressParts.join(", ").trim()
        ?? "",
      ) || (addressParts.length ? addressParts.join(", ").trim() : "Tacloban City, Leyte");
      option.append(name, address);
      option.addEventListener("click", () => select(item));
      results.append(option);
    });
  };

  const search = async (term) => {
    const localMatches = searchBarangays(barangays, term, { limit });
    let extraMatches = [];
    let extraError = null;
    if (searchExtra) {
      try {
        extraMatches = await searchExtra(term, requestController.signal);
      } catch (error) {
        if (requestController.signal.aborted) return;
        extraError = error;
      }
    }
    if (requestController.signal.aborted || input.value.trim() !== term) return;

    const localNames = new Set(localMatches.map((item) => item.name.toLocaleLowerCase()));
    const resultsToShow = searchBarangays(
      [...localMatches, ...extraMatches.filter((item) => !localNames.has(item.name.toLocaleLowerCase()))],
      term,
      { limit },
    );
    paint(resultsToShow, extraError && !resultsToShow.length
      ? "Place search is unavailable."
      : "No matching barangay");
    if (extraError) onError?.(extraError);
  };

  const inputHandler = () => {
    clearTimeout(debounceTimer);
    requestController?.abort();
    const term = input.value.trim();
    if (!term) {
      close();
      return;
    }
    requestController = new AbortController();
    input.setAttribute("aria-expanded", "true");
    results.hidden = false;
    if (!outsidePointerListenerAttached) {
      document.addEventListener("pointerdown", closeOnOutsidePointer);
      outsidePointerListenerAttached = true;
    }
    results.replaceChildren();
    const loading = document.createElement("span");
    loading.className = "search-loading";
    loading.textContent = "Searching…";
    results.append(loading);
    debounceTimer = window.setTimeout(() => void search(term), 150);
  };
  input.addEventListener("input", inputHandler);

  const keydownHandler = (event) => {
    const options = [...results.querySelectorAll('[role="option"]')];
    if (event.key === "Escape") {
      close();
      return;
    }
    if (!options.length || results.hidden) {
      if (event.key === "Enter" && input.value.trim()) {
        event.preventDefault();
        const first = searchBarangays(barangays, input.value, { limit: 1 })[0];
        if (first) select(first);
      }
      return;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const direction = event.key === "ArrowDown" ? 1 : -1;
      activeIndex = activeIndex < 0
        ? (direction > 0 ? 0 : options.length - 1)
        : (activeIndex + direction + options.length) % options.length;
      options.forEach((option, index) => {
        option.setAttribute("aria-selected", String(index === activeIndex));
      });
      input.setAttribute("aria-activedescendant", options[activeIndex].id);
      options[activeIndex].scrollIntoView({ block: "nearest" });
    } else if (event.key === "Enter") {
      event.preventDefault();
      const selectedIndex = activeIndex >= 0 ? activeIndex : 0;
      select(currentSearchResults[selectedIndex]);
    }
  };
  input.addEventListener("keydown", keydownHandler);

  return () => {
    clearTimeout(debounceTimer);
    requestController?.abort();
    if (outsidePointerListenerAttached) document.removeEventListener("pointerdown", closeOnOutsidePointer);
    input.removeEventListener("input", inputHandler);
    input.removeEventListener("keydown", keydownHandler);
  };
}
