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

const form = document.getElementById("home-form");
const body = form.querySelector("[name=body]");
form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (await send("PUT", "/api/admin/home", { body: body.value })) ui.reload("저장했습니다. 메인화면에 바로 보입니다.");
});
form.querySelector("[data-default]").addEventListener("click", async () => {
    if (!await ui.confirm({ title: "기본 글 불러오기", body: "편집 중인 내용을 기본 글로 바꿉니다. 저장하기 전에는 메인화면이 바뀌지 않습니다.", ok: "불러오기" })) return;
    const data = await send("GET", "/api/admin/home");
    if (data) body.value = data.default;
});
