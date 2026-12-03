const GB = 1073741824;

function values(form, emptyAsNull) {
    const out = {};
    form.querySelectorAll("input[type=number]").forEach((input) => {
        if (input.value === "") {
            if (emptyAsNull) out[input.name] = null;
            return;
        }
        const n = Number(input.value);
        out[input.name] = input.hasAttribute("data-gb") ? Math.round(n * GB) : n;
    });
    return out;
}

document.getElementById("settings").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (await ui.send("PUT", "/api/admin/settings", values(e.target, false))) ui.reload("전역 기본값을 저장했습니다.");
});

document.getElementById("runtime").addEventListener("submit", async (e) => {
    e.preventDefault();
    // 빈 칸·"환경변수 값"은 null(저장한 값을 지우고 환경변수를 따름)
    const body = values(e.target, true);
    e.target.querySelectorAll("select").forEach((select) => {
        body[select.name] = select.value === "" ? null : select.value === "1";
    });
    if (await ui.send("PUT", "/api/admin/runtime-settings", body)) ui.reload("서버 설정을 저장했습니다. 1분 안에 반영됩니다.");
});
