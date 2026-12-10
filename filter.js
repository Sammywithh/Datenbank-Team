const field = document.querySelector("#filter");
const select = document.querySelector("#students");
const options = Array.from(select.options).slice(1);
field.addEventListener("input", () => {
    const terms = field.value.trim().toLocaleLowerCase("de").split(/\s+/);
    const matches = options.filter(option => {
        const name = option.textContent.toLocaleLowerCase("de");
        return terms.every(term => /^\d+$/.test(term) ? option.value === term : name.includes(term));
    });
    const hint = matches.length ? "Bitte auswählen" : "Keine Treffer";
    select.replaceChildren(new Option(hint, ""), ...matches);
    select.value = "";
});
