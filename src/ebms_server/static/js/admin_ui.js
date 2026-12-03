// 관리자 화면 공통: 알림(toast), 확인·입력 창(ask), 저장 뒤 새로 읽기(reload), 시각 표시, 메뉴 배지.
// 브라우저 기본 alert·confirm·prompt는 쓰지 않습니다(저장했는지 안 보이고, 사유·기간 입력이 불편해서).
const ui = (() => {
    const FLASH = "ebms-admin-flash";

    function toast(message, kind = "success") {
        const box = document.getElementById("toasts");
        if (!box) return;
        const el = document.createElement("div");
        el.className = `toast align-items-center border-0 text-bg-${kind}`;
        el.setAttribute("role", kind === "danger" ? "alert" : "status");
        const wrap = document.createElement("div");
        wrap.className = "d-flex";
        const body = document.createElement("div");
        body.className = "toast-body admin-pre-line";
        body.textContent = message;
        const close = document.createElement("button");
        close.type = "button";
        close.className = "btn-close btn-close-white me-2 m-auto";
        close.setAttribute("data-bs-dismiss", "toast");
        close.setAttribute("aria-label", "닫기");
        wrap.append(body, close);
        el.append(wrap);
        box.append(el);
        const t = new bootstrap.Toast(el, { delay: kind === "danger" ? 10000 : 3000 });
        el.addEventListener("hidden.bs.toast", () => el.remove());
        t.show();
    }

    const error = (message) => toast(message || "실패했습니다.", "danger");

    // 응답의 오류 문구(FastAPI detail: 문자열 또는 검증 오류 목록)
    async function detail(res) {
        const data = await res.json().catch(() => ({}));
        const d = data.detail;
        if (Array.isArray(d)) return d.map((x) => x.msg).join("\n");
        return d || `실패했습니다 (${res.status})`;
    }

    // fetch 후 실패면 알림을 띄우고 false
    async function send(method, url, body) {
        const res = await fetch(url, {
            method,
            headers: { "Content-Type": "application/json" },
            body: body === undefined ? undefined : JSON.stringify(body),
        });
        if (!res.ok) {
            error(await detail(res));
            return false;
        }
        return true;
    }

    // 확인·입력 창. fields: [{name, label, type, placeholder, value, options:[[v,text]], help, required, match}]
    // 확인하면 {name: 값} (fields가 없으면 {}), 취소하면 null.
    let modal = null;
    function ask({ title, body = "", fields = [], ok = "확인", danger = false }) {
        const el = document.getElementById("ask-modal");
        modal ||= new bootstrap.Modal(el);
        document.getElementById("ask-title").textContent = title;
        document.getElementById("ask-body").textContent = body;
        const okBtn = document.getElementById("ask-ok");
        okBtn.textContent = ok;
        okBtn.className = "btn " + (danger ? "btn-danger" : "btn-primary");
        const err = document.getElementById("ask-error");
        err.classList.add("d-none");
        const box = document.getElementById("ask-fields");
        box.replaceChildren(...fields.map((f, i) => {
            const div = document.createElement("div");
            div.className = "mb-2";
            const id = `ask-f${i}`;
            const label = document.createElement("label");
            label.className = "form-label small";
            label.htmlFor = id;
            label.textContent = f.label;
            let input;
            if (f.options) {
                input = document.createElement("select");
                input.className = "form-select";
                for (const [v, text] of f.options) input.append(new Option(text, v));
            } else {
                input = document.createElement("input");
                input.className = "form-control";
                input.type = f.type || "text";
                input.autocomplete = "off";
                if (f.placeholder) input.placeholder = f.placeholder;
            }
            input.id = id;
            input.name = f.name;
            if (f.value !== undefined) input.value = f.value;
            div.append(label, input);
            if (f.help) div.append(Object.assign(document.createElement("div"), { className: "form-text", textContent: f.help }));
            return div;
        }));
        const form = document.getElementById("ask-form");
        return new Promise((resolve) => {
            let result = null;
            const submit = (e) => {
                e.preventDefault();
                const values = {};
                for (const f of fields) {
                    const v = form.elements[f.name].value.trim();
                    if (f.required && !v) { err.textContent = `${f.label}을(를) 입력하세요.`; err.classList.remove("d-none"); return; }
                    if (f.match !== undefined && v !== String(f.match)) { err.textContent = `${f.label}이(가) 맞지 않습니다.`; err.classList.remove("d-none"); return; }
                    values[f.name] = v;
                }
                result = values;
                modal.hide();
            };
            form.addEventListener("submit", submit);
            el.addEventListener("shown.bs.modal", () => (box.querySelector("input,select") || okBtn).focus(), { once: true });
            el.addEventListener("hidden.bs.modal", () => {
                form.removeEventListener("submit", submit);
                resolve(result);
            }, { once: true });
            modal.show();
        });
    }

    const confirm = async (opts) => (await ask(opts)) !== null;

    // 저장 뒤 서버가 그린 화면을 새로 읽되, 알림과 스크롤 위치를 이어갑니다.
    function reload(message = "저장했습니다.") {
        try { sessionStorage.setItem(FLASH, JSON.stringify({ message, y: window.scrollY, path: location.pathname })); } catch { /* 저장소를 못 쓰면 알림만 생략 */ }
        location.reload();
    }

    function restore() {
        let flash = null;
        try {
            flash = JSON.parse(sessionStorage.getItem(FLASH) || "null");
            sessionStorage.removeItem(FLASH);
        } catch { /* 무시 */ }
        if (!flash || flash.path !== location.pathname) return;
        window.scrollTo(0, flash.y || 0);
        toast(flash.message);
    }

    // 시각: data-time(날짜+시각), data-date(날짜+시각, 예전 이름), data-ago("3분 전")
    function formatTimes(root = document) {
        root.querySelectorAll("[data-time],[data-date]").forEach((el) => {
            el.textContent = new Date(Number(el.dataset.time || el.dataset.date) * 1000).toLocaleString();
        });
        root.querySelectorAll("[data-ago]").forEach((el) => {
            el.textContent = ago(Number(el.dataset.ago));
            el.title = new Date(Number(el.dataset.ago) * 1000).toLocaleString();
        });
    }

    function ago(unix) {
        const s = Math.round(Date.now() / 1000 - unix);
        const abs = Math.abs(s);
        const unit = abs < 60 ? [abs, "초"] : abs < 3600 ? [Math.floor(abs / 60), "분"] : abs < 86400 ? [Math.floor(abs / 3600), "시간"] : [Math.floor(abs / 86400), "일"];
        return `${unit[0]}${unit[1]} ${s >= 0 ? "전" : "뒤"}`;
    }

    // 왼쪽 메뉴 배지(할 일 수). 개요 요약을 한 번 읽습니다.
    async function badges() {
        try {
            const res = await fetch("/api/admin/overview/badges");
            if (!res.ok) return;
            const data = await res.json();
            for (const [key, [count, kind]] of Object.entries(data)) {
                const el = document.querySelector(`[data-badge="${key}"]`);
                if (!el || !count) continue;
                el.textContent = count;
                el.classList.add(`text-bg-${kind}`);
                el.classList.remove("d-none");
            }
        } catch { /* 배지는 없어도 됩니다 */ }
    }

    // 진행 막대 폭(CSP 때문에 style 속성 대신 data-width)
    function widths(root = document) {
        root.querySelectorAll("[data-width]").forEach((el) => { el.style.width = `${Number(el.dataset.width)}%`; });
    }

    // 좁은 화면 표(.table-stack): 칸마다 머리글을 data-label로 붙입니다. 스크립트가 나중에 그리는 줄도 따라 붙입니다.
    function labelTable(table) {
        const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
        table.querySelectorAll("tbody tr").forEach((tr) => {
            [...tr.children].forEach((td, i) => {
                if (td.tagName === "TD" && td.colSpan === 1 && heads[i] && !td.hasAttribute("data-label")) td.dataset.label = heads[i];
            });
        });
    }
    function stackTables() {
        document.querySelectorAll("table.table-stack").forEach((table) => {
            labelTable(table);
            const body = table.querySelector("tbody");
            if (body) new MutationObserver(() => labelTable(table)).observe(body, { childList: true });
        });
    }

    document.addEventListener("DOMContentLoaded", () => {
        stackTables();
        formatTimes();
        widths();
        restore();
        badges();
    });

    return { toast, error, detail, send, ask, confirm, reload, formatTimes, ago };
})();
