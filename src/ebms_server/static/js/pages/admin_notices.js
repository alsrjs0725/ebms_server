function pad(n) { return String(n).padStart(2, "0"); }

// unix 초 <-> datetime-local 값(브라우저 시간대)
function toLocal(unix) {
    const d = new Date(unix * 1000);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

document.querySelectorAll("input[data-unix]").forEach((input) => {
    if (input.dataset.unix) input.value = toLocal(Number(input.dataset.unix));
});

function values(form) {
    const unix = (name) => {
        const v = form.querySelector(`[name=${name}]`).value;
        return v ? Math.floor(new Date(v).getTime() / 1000) : null;
    };
    return {
        title: form.querySelector("[name=title]").value,
        body: form.querySelector("[name=body]").value,
        level: form.querySelector("[name=level]").value,
        published: form.querySelector("[name=published]").checked,
        starts_at: unix("starts_at"),
        ends_at: unix("ends_at"),
    };
}

async function send(method, url, body) {
    const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) {
        const data = await res.json().catch(() => ({}));
        const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("\n") : data.detail;
        ui.error(detail || `실패했습니다 (${res.status})`);
        return false;
    }
    return true;
}

document.getElementById("create").addEventListener("submit", async (e) => {
    e.preventDefault();
    if (await send("POST", "/api/admin/notices", values(e.target))) ui.reload("공지를 등록했습니다.");
});

document.querySelectorAll("form.notice").forEach((form) => {
    const url = `/api/admin/notices/${form.dataset.id}`;
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (await send("PUT", url, values(form))) ui.reload("공지를 저장했습니다.");
    });
    form.querySelector("[data-delete]").addEventListener("click", async () => {
        if (!await ui.confirm({ title: "공지 삭제", body: "이 공지를 삭제합니다.", ok: "삭제", danger: true })) return;
        if (await send("DELETE", url)) ui.reload("공지를 삭제했습니다.");
    });
});

// 목록 줄을 누르면 아래에 편집 칸을 펼칩니다(저장 뒤에도 #notice-번호로 유지).
function toggle(id, open) {
    const row = document.querySelector(`[data-toggle-notice="${id}"]`);
    const detail = document.getElementById(`notice-${id}`);
    if (!row || !detail) return;
    const show = open ?? detail.classList.contains("d-none");
    detail.classList.toggle("d-none", !show);
    row.setAttribute("aria-expanded", show);
    row.classList.toggle("table-active", show);
    if (show) history.replaceState(null, "", `#notice-${id}`);
}
document.querySelectorAll("[data-toggle-notice]").forEach((row) => {
    row.addEventListener("click", () => toggle(row.dataset.toggleNotice));
    row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(row.dataset.toggleNotice); } });
});
if (location.hash.startsWith("#notice-")) toggle(location.hash.slice(8), true);
