async function send(method, url, body) {
    const res = await fetch(url, {
        method,
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
        const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("\n") : data.detail;
        ui.error(detail || `실패했습니다 (${res.status})`);
        return null;
    }
    return data;
}

document.querySelectorAll("form.policy-form").forEach((form) => {
    const kind = form.dataset.kind;
    const body = form.querySelector("[name=body]");
    form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const effective_on = form.querySelector("[name=effective_on]").value || null;
        if (await send("POST", `/api/admin/policies/${kind}`, { body: body.value, effective_on })) ui.reload("새 판으로 저장했습니다.");
    });
    form.querySelector("[data-template]").addEventListener("click", async () => {
        if (!await ui.confirm({ title: "기본 템플릿 불러오기", body: "편집 중인 내용을 기본 템플릿으로 바꿉니다. 저장하기 전에는 공개 페이지가 바뀌지 않습니다.", ok: "불러오기" })) return;
        const data = await send("GET", `/api/admin/policies/${kind}/template`);
        if (data) body.value = data.body;
    });
});

document.querySelectorAll("[data-delete]").forEach((button) => {
    button.addEventListener("click", async () => {
        if (!await ui.confirm({ title: "판 삭제", body: "이 판을 삭제합니다. 변경 이력에서도 사라집니다.", ok: "삭제", danger: true })) return;
        if (await send("DELETE", `/api/admin/policies/versions/${button.dataset.delete}`)) ui.reload("삭제했습니다.");
    });
});
