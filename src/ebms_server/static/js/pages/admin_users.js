const GB = 1073741824;

function values(form) {
    const out = {};
    form.querySelectorAll("input[type=number]").forEach((input) => {
        if (input.value === "") { out[input.name] = null; return; }
        const n = Number(input.value);
        out[input.name] = input.hasAttribute("data-gb") ? Math.round(n * GB) : n;
    });
    return out;
}

// 줄을 누르면 아래 편집 칸을 펼칩니다. 저장 뒤 새로 읽어도 펼친 줄은 주소(#user-...)로 유지합니다.
function toggle(id, open) {
    const row = document.querySelector(`[data-toggle-user="${id}"]`);
    const detail = document.getElementById(`user-${id}`);
    if (!row || !detail) return;
    const show = open ?? detail.classList.contains("d-none");
    detail.classList.toggle("d-none", !show);
    row.setAttribute("aria-expanded", show);
    row.classList.toggle("table-active", show);
    if (show) history.replaceState(null, "", `${location.search}#user-${id}`);
}
document.querySelectorAll("[data-toggle-user]").forEach((row) => {
    row.addEventListener("click", () => toggle(row.dataset.toggleUser));
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(row.dataset.toggleUser); } });
});
if (location.hash.startsWith("#user-")) toggle(location.hash.slice(6), true);
else if (document.querySelectorAll("[data-toggle-user]").length === 1) toggle(document.querySelector("[data-toggle-user]").dataset.toggleUser, true);

document.querySelectorAll("form.user").forEach((form) => {
    const url = `/api/admin/users/${form.dataset.id}`;
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (await ui.send("PUT", url, values(form))) ui.reload("한도를 저장했습니다.");
    });
    form.querySelector("[data-refill]").addEventListener("click", async () => {
        if (await ui.send("POST", `${url}/refill`)) ui.reload("티켓을 가득 채웠습니다.");
    });
    const status = form.querySelector("[data-status]");
    status?.addEventListener("click", async () => {
        const body = { status: status.dataset.status };
        if (body.status === "active") {
            if (!await ui.confirm({ title: "정지 해제", body: `${status.dataset.name} 님의 정지를 풉니다.`, ok: "정지 해제" })) return;
            if (await ui.send("PUT", url, body)) ui.reload("정지를 풀었습니다.");
            return;
        }
        const got = await ui.ask({
            title: `${status.dataset.name} 님 정지`,
            body: "정지하는 동안 로그인과 모든 API를 쓸 수 없습니다.",
            fields: [{ name: "days", label: "기간", options: [["1", "1일"], ["3", "3일"], ["7", "7일"], ["30", "30일"], ["", "무기한"], ["custom", "직접 입력"]] },
                     { name: "custom", label: "직접 입력(일)", type: "number", placeholder: "기간에서 '직접 입력'을 고르면 씁니다" }],
            ok: "정지",
            danger: true,
        });
        if (!got) return;
        const days = got.days === "custom" ? got.custom : got.days;
        if (days !== "") {
            const n = Number(days);
            if (!(n > 0)) { ui.error("일수는 0보다 큰 숫자로 입력하세요."); return; }
            body.banned_until = Math.floor(Date.now() / 1000 + n * 86400);
        }
        if (await ui.send("PUT", url, body)) ui.reload("정지했습니다.");
    });
});
