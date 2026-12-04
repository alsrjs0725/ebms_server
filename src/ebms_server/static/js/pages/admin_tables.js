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

async function busy(button, action, done = "완료했습니다.") {
    button.disabled = true;
    try {
        if (await action()) ui.reload(done);
    } finally {
        button.disabled = false;
    }
}

document.getElementById("create").addEventListener("submit", (e) => {
    e.preventDefault();
    const button = e.submitter;
    busy(button, () => send("POST", "/api/admin/tables", { url: e.target.querySelector("[name=url]").value }), "난이도표를 등록했습니다.");
});

document.querySelectorAll("tr[data-id]").forEach((row) => {
    const url = `/api/admin/tables/${row.dataset.id}`;
    const refresh = row.querySelector("[data-refresh]");
    refresh.addEventListener("click", () => busy(refresh, () => send("POST", `${url}/refresh`), "다시 읽었습니다."));
    const del = row.querySelector("[data-delete]");
    del.addEventListener("click", async () => {
        if (!await ui.confirm({ title: "난이도표 삭제", body: "클라이언트에서 이 표를 고른 사용자는 다음 동기화부터 받지 않습니다.", ok: "삭제", danger: true })) return;
        busy(del, () => send("DELETE", url), "삭제했습니다.");
    });
});

const gingerrush = document.querySelector("[data-gingerrush-refresh]");
gingerrush?.addEventListener("click", () => busy(gingerrush, () => send("POST", "/api/admin/gingerrush/refresh"), "갱신을 시작했습니다. 몇 분 걸립니다."));

const dbExport = document.querySelector("[data-db-export]");
dbExport?.addEventListener("click", () => busy(dbExport, () => send("POST", "/api/admin/db_export"), "내보내기를 시작했습니다."));
