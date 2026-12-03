// 곡 목록·사용 중지 곡·임포트 검토 중 지금 보이는 화면(admin_songs.html이 주소에 따라 하나만 보여줌)
const TAB = !document.getElementById("tab-import").classList.contains("d-none") ? "import"
    : !document.getElementById("tab-deleted").classList.contains("d-none") ? "deleted" : "songs";

// ---- 곡 목록 ----
const songRows = document.getElementById("song-rows");
const songDetail = document.getElementById("song-detail");
// 다른 화면에서 /admin/songs?q=곡번호로 열면 그 검색어로 시작합니다.
let songQuery = new URLSearchParams(location.search).get("q") || "";
let songPage = 1;
let currentSong = null;

function size(n) {
    if (n < 1024) return `${n}B`;
    if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)}KB`;
    if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)}MB`;
    return `${(n / 1024 ** 3).toFixed(2)}GB`;
}

// 쪽 번호 목록: 처음·이전·현재 앞뒤 2쪽·다음·끝
function renderPager(nav, data, go) {
    nav.replaceChildren();
    if (data.pages <= 1) return;
    const ul = document.createElement("ul");
    ul.className = "pagination pagination-sm flex-wrap mb-1";
    const item = (label, page, { active = false, disabled = false, aria } = {}) => {
        const li = document.createElement("li");
        li.className = "page-item" + (active ? " active" : "") + (disabled ? " disabled" : "");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "page-link";
        btn.textContent = label;
        if (aria) btn.setAttribute("aria-label", aria);
        if (active) btn.setAttribute("aria-current", "page");
        if (!active && !disabled) btn.addEventListener("click", () => go(page));
        li.append(btn);
        ul.append(li);
    };
    const { page, pages } = data;
    item("«", 1, { disabled: page === 1, aria: "첫 쪽" });
    item("‹", page - 1, { disabled: page === 1, aria: "이전 쪽" });
    const from = Math.max(1, Math.min(page - 2, pages - 4));
    const to = Math.min(pages, from + 4);
    for (let p = from; p <= to; p++) item(String(p), p, { active: p === page });
    item("›", page + 1, { disabled: page === pages, aria: "다음 쪽" });
    item("»", pages, { disabled: page === pages, aria: "끝 쪽" });
    const info = document.createElement("div");
    info.className = "text-muted small";
    info.textContent = `${page} / ${pages}쪽 · 모두 ${data.total}개`;
    nav.append(ul, info);
}

async function loadSongs(page = 1) {
    const res = await fetch(`/api/admin/songs?${new URLSearchParams({ q: songQuery, page })}`);
    if (!res.ok) { ui.error(await detail(res)); return; }
    const data = await res.json();
    if (page > data.pages) return loadSongs(data.pages);  // 마지막 쪽 곡을 사용 중지한 경우
    songPage = data.page;
    songRows.replaceChildren();
    for (const song of data.items) {
        const tr = document.createElement("tr");
        tr.style.cursor = "pointer";
        tr.dataset.id = song.id;
        tr.tabIndex = 0;
        tr.classList.toggle("table-active", currentSong?.id === song.id);
        for (const [text, cls] of [[song.id, ""], [song.folder || "(이름 없음)", "text-break"], [song.charts, "text-end"], [size(song.size), "text-end text-nowrap"]]) {
            const td = document.createElement("td");
            td.className = cls;
            td.textContent = text;
            tr.append(td);
        }
        tr.addEventListener("click", () => openSong(song.id));
        tr.addEventListener("keydown", (e) => { if (e.key === "Enter") openSong(song.id); });
        songRows.append(tr);
    }
    document.getElementById("song-empty").classList.toggle("d-none", data.items.length > 0);
    renderPager(document.getElementById("song-pager"), data, loadSongs);
}

document.getElementById("song-search").addEventListener("submit", (e) => {
    e.preventDefault();
    songQuery = document.getElementById("song-q").value.trim();
    loadSongs(1);
});

// ---- 사용 중지한 곡 ----
const deletedRows = document.getElementById("deleted-rows");
let deletedQuery = "";
let deletedPage = 1;
let deletedLoaded = false;

async function loadDeleted(page = 1) {
    const res = await fetch(`/api/admin/songs/deleted?${new URLSearchParams({ q: deletedQuery, page })}`);
    if (!res.ok) { ui.error(await detail(res)); return; }
    const data = await res.json();
    if (page > data.pages) return loadDeleted(data.pages);  // 마지막 쪽 곡을 복원한 경우
    deletedPage = data.page;
    deletedRows.replaceChildren();
    for (const row of data.items) {
        const tr = document.createElement("tr");
        const when = new Date(row.deleted_at * 1000).toLocaleString();
        const who = row.deleted_by_name || row.deleted_by || "";
        for (const [text, cls] of [
            [row.song_id, ""],
            [`${row.folder || "(이름 없음)"} · 차트 ${row.charts}개 · ${size(row.size)}`, "text-break"],
            [row.reason || "(사유 없음)", "text-break" + (row.reason ? "" : " text-muted")],
            [`${when}${who ? " · " + who : ""}`, "text-nowrap"],
        ]) {
            const td = document.createElement("td");
            td.className = cls;
            td.textContent = text;
            tr.append(td);
        }
        const td = document.createElement("td");
        td.className = "text-nowrap";
        if (row.purged_at) {
            // 삭제한 곡: 옮겨 둔 파일이 없어 복원할 수 없습니다.
            const badge = document.createElement("span");
            badge.className = "badge text-bg-secondary";
            badge.textContent = "삭제됨";
            badge.title = new Date(row.purged_at * 1000).toLocaleString();
            td.append(badge);
        } else {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn btn-sm btn-outline-primary text-nowrap me-1";
            btn.textContent = "복원";
            btn.addEventListener("click", () => restoreSong(row, btn));
            const purge = document.createElement("button");
            purge.type = "button";
            purge.className = "btn btn-sm btn-outline-danger text-nowrap";
            purge.textContent = "삭제";
            purge.addEventListener("click", () => purgeSong(row, purge));
            td.append(btn, purge);
        }
        tr.append(td);
        deletedRows.append(tr);
    }
    document.getElementById("deleted-empty").classList.toggle("d-none", data.items.length > 0);
    renderPager(document.getElementById("deleted-pager"), data, loadDeleted);
    deletedLoaded = true;
}

async function purgeSong(row, btn) {
    const ok = await ui.ask({
        title: `#${row.song_id} ${row.folder} 삭제`,
        body: "서버에 옮겨 둔 파일까지 지워 다시 복원할 수 없습니다.\n사용 중지와 달리 같은 차트를 다시 임포트하면 막지 않습니다.",
        fields: [{ name: "id", label: `확인을 위해 곡 번호 ${row.song_id} 입력`, match: row.song_id, required: true }],
        ok: "삭제",
        danger: true,
    });
    if (!ok) return;
    btn.disabled = true;
    try {
        const res = await fetch(`/api/admin/songs/${row.song_id}/purge`, { method: "POST" });
        if (!res.ok) { ui.error(await detail(res)); return; }
        loadDeleted(deletedPage);
        ui.toast(`#${row.song_id}을(를) 삭제했습니다.`);
    } finally {
        btn.disabled = false;
    }
}

async function restoreSong(row, btn) {
    if (!await ui.confirm({ title: "곡 복원", body: `#${row.song_id} ${row.folder} 곡을 같은 번호로 복원합니다. 클라이언트는 다음 동기화 때 다시 받습니다.`, ok: "복원" })) return;
    btn.disabled = true;
    try {
        const res = await fetch(`/api/admin/songs/${row.song_id}/restore`, { method: "POST" });
        if (!res.ok) { ui.error(await detail(res)); return; }
        loadDeleted(deletedPage);
        loadSongs(songPage);
        ui.toast(`#${row.song_id}을(를) 복원했습니다.`);
    } finally {
        btn.disabled = false;
    }
}

document.getElementById("deleted-search").addEventListener("submit", (e) => {
    e.preventDefault();
    deletedQuery = document.getElementById("deleted-q").value.trim();
    loadDeleted(1);
});
if (TAB === "deleted") loadDeleted(1);

// ---- 파일 구조 ----
// 파일의 종류: kind(play/pre)와, 차트면 chart. 체크한 종류에 하나라도 속하면 보입니다(종류가 없는 파일은 항상 보임).
const fileFilter = document.getElementById("file-filter");

function fileCategories(file) {
    const cats = [];
    if (file.kind) cats.push(file.kind);
    if (file.chart) cats.push("chart");
    return cats;
}

function visibleFiles(files) {
    const shown = new Set([...fileFilter.querySelectorAll("input:checked")].map((el) => el.value));
    return files.filter((f) => {
        const cats = fileCategories(f);
        return !cats.length || cats.some((c) => shown.has(c));
    });
}

function renderTree() {
    const song = currentSong;
    const box = document.getElementById("song-tree");
    // 펼쳐 둔 폴더는 필터를 바꿔도 유지합니다.
    const opened = new Set([...box.querySelectorAll("details[open]")].map((d) => d.dataset.path));
    const files = visibleFiles(song.files);
    if (!files.length) {
        box.innerHTML = '<p class="text-muted mb-0">보일 파일이 없습니다.</p>';
        return;
    }
    const tree = renderNode(fileTree(files), song.id, "");
    tree.classList.remove("ms-3");
    const details = tree.querySelectorAll("details");
    details.forEach((d) => { if (opened.has(d.dataset.path)) d.open = true; });
    // 처음 열 때 최상위 폴더 하나만 있으면 펼쳐 둡니다.
    const top = tree.querySelectorAll(":scope > li > details");
    if (!opened.size && top.length === 1) top[0].open = true;
    box.replaceChildren(tree);
}

fileFilter.addEventListener("change", () => { if (currentSong) renderTree(); });

function fileTree(files) {
    // "a/b/c.wav" 경로를 폴더별로 묶습니다.
    const root = { dirs: new Map(), files: [] };
    for (const file of files) {
        const parts = file.path.split("/");
        let node = root;
        for (const part of parts.slice(0, -1)) {
            if (!node.dirs.has(part)) node.dirs.set(part, { dirs: new Map(), files: [] });
            node = node.dirs.get(part);
        }
        node.files.push({ ...file, name: parts[parts.length - 1] });
    }
    return root;
}

function nodeSize(node) {
    let total = node.files.reduce((sum, f) => sum + f.size, 0);
    let count = node.files.length;
    for (const dir of node.dirs.values()) {
        const [s, c] = nodeSize(dir);
        total += s;
        count += c;
    }
    return [total, count];
}

function renderNode(node, songId, base) {
    const ul = document.createElement("ul");
    ul.className = "list-unstyled ms-3 mb-0";
    const byName = (a, b) => a.localeCompare(b);
    for (const name of [...node.dirs.keys()].sort(byName)) {
        const dir = node.dirs.get(name);
        const [total, count] = nodeSize(dir);
        const li = document.createElement("li");
        const details = document.createElement("details");
        details.dataset.path = base + name + "/";
        const summary = document.createElement("summary");
        summary.textContent = `📁 ${name}/ `;
        const meta = document.createElement("span");
        meta.className = "text-muted";
        meta.textContent = `(${count}개, ${size(total)})`;
        summary.append(meta);
        details.append(summary, renderNode(dir, songId, base + name + "/"));
        li.append(details);
        ul.append(li);
    }
    for (const file of node.files.sort((a, b) => byName(a.name, b.name))) {
        const li = document.createElement("li");
        li.className = "d-flex gap-2 align-items-baseline";
        const a = document.createElement("a");
        a.href = `/api/admin/songs/${songId}/file?path=${encodeURIComponent(file.path)}`;
        a.className = "text-break";
        a.textContent = file.name;
        a.title = `${file.path} 받기`;
        const meta = document.createElement("span");
        meta.className = "text-muted text-nowrap";
        meta.textContent = size(file.size);
        li.append(a, meta);
        if (file.chart) {
            const badge = document.createElement("span");
            badge.className = "badge text-bg-primary";
            badge.textContent = "차트";
            li.append(badge);
        }
        if (file.kind) {
            const badge = document.createElement("span");
            badge.className = "badge " + (file.kind === "pre" ? "text-bg-info" : "text-bg-light border");
            badge.textContent = file.kind === "pre" ? "사전" : "플레이";
            badge.title = file.kind === "pre" ? "사전 다운로드 파일(배너·프리뷰 등)" : "플레이할 때 받는 파일";
            li.append(badge);
        }
        ul.append(li);
    }
    return ul;
}

async function openSong(id) {
    const res = await fetch(`/api/admin/songs/${id}`);
    if (!res.ok) { ui.error(await detail(res)); return; }
    const song = await res.json();
    currentSong = song;
    songRows.querySelectorAll("tr").forEach((tr) => tr.classList.toggle("table-active", Number(tr.dataset.id) === id));
    document.getElementById("song-title").textContent = `#${song.id} ${song.folder || "(이름 없음)"}`;
    document.getElementById("song-meta").textContent =
        `zip ${size(song.size)} · 파일 ${song.files.length}개 · 차트 ${song.charts.length}개 · sha256 ${song.sha256.slice(0, 16)}…`;
    document.getElementById("song-zip").href = `/api/admin/songs/${song.id}/zip`;
    for (const cat of ["play", "pre", "chart"]) {
        const n = song.files.filter((f) => fileCategories(f).includes(cat)).length;
        fileFilter.querySelector(`[data-count="${cat}"]`).textContent = `(${n})`;
    }
    document.getElementById("song-tree").replaceChildren();
    renderTree();
    songDetail.classList.remove("d-none");
    document.getElementById("song-placeholder").classList.remove("d-xl-block");  // 넓은 화면 전용 안내를 숨김
    // 주소(?song=번호)로 이 곡을 다시 열거나 공유할 수 있게 합니다.
    const params = new URLSearchParams(location.search);
    params.set("song", song.id);
    history.replaceState(null, "", `/admin/songs?${params}`);
    songDetail.scrollIntoView({ behavior: "smooth", block: "nearest" });
}

document.getElementById("song-delete").addEventListener("click", async () => {
    const song = currentSong;
    if (!song) return;
    const got = await ui.ask({
        title: `#${song.id} ${song.folder} 사용 중지`,
        body: `곡 파일은 서버의 var/unused로 옮기고, 번호 ${song.id}는 결번으로 남아 나중에 복원할 수 있습니다.\n사용자 클라이언트에서는 다음 동기화 때 목록에서 사라집니다.`,
        fields: [
            { name: "reason", label: "사유(사용 중지 목록에 남습니다)", placeholder: "예: 키음 오염" },
            { name: "id", label: `확인을 위해 곡 번호 ${song.id} 입력`, match: song.id, required: true },
        ],
        ok: "사용 중지",
        danger: true,
    });
    if (!got) return;
    const reason = got.reason;
    const btn = document.getElementById("song-delete");
    btn.disabled = true;
    try {
        const res = await fetch(`/api/admin/songs/${song.id}`, {
            method: "DELETE",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ reason }),
        });
        if (!res.ok) { ui.error(await detail(res)); return; }
        songDetail.classList.add("d-none");
        document.getElementById("song-placeholder").classList.add("d-xl-block");
        currentSong = null;
        history.replaceState(null, "", "/admin/songs");
        loadSongs(songPage);
        deletedLoaded = false;
        ui.toast(`#${song.id}을(를) 사용 중지했습니다.`);
    } finally {
        btn.disabled = false;
    }
});

document.getElementById("song-q").value = songQuery;
if (TAB === "songs") {
    loadSongs(1);
    const opened = Number(new URLSearchParams(location.search).get("song"));
    if (opened) openSong(opened);
}

// ---- 곡 임포트 ----
const MB = 1024 * 1024;
const MIN_CHUNK = MB / 4;
let chunkSize = 32 * MB;  // 프록시가 413을 주면 줄입니다.
// 연결이 끊기거나 서버가 5xx를 주면 이만큼 다시 보냅니다(최대 30초 간격, 약 10분). 서버를 다시 시작하는 동안에도 이어집니다.
const MAX_FAILURES = 24;
let cancelled = false;
let currentUpload = null;

const form = document.getElementById("upload");
const scan = document.getElementById("scan");
const cancel = document.getElementById("cancel");
const state = document.getElementById("upload-state");
const label = document.getElementById("upload-label");
const bar = state.querySelector(".progress-bar");

function gb(n) { return (n / 1024 ** 3).toFixed(2) + "GB"; }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function detail(res) {
    const text = await res.text().catch(() => "");
    try { return JSON.parse(text).detail || text; } catch { return text || `HTTP ${res.status}`; }
}

async function postJson(url, body) {
    const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await detail(res));
    return res.json();
}

function progress(file, sent, index, count) {
    const pct = file.size ? Math.floor((sent / file.size) * 100) : 100;
    bar.style.width = `${pct}%`;
    bar.textContent = `${pct}%`;
    label.textContent = `${index + 1}/${count} ${file.name}: ${gb(sent)} / ${gb(file.size)}`;
}

// 조각을 이만큼 동시에 보냅니다. 서버는 조각을 제자리에 쓰므로 순서는 상관없고, 왕복 대기가 겹쳐 빨라집니다.
const PARALLEL = 4;

async function uploadFile(file, index, count) {
    const upload = await postJson("/api/admin/import/uploads", { filename: file.name, size: file.size });
    currentUpload = upload.id;
    // 보낼 구간. 실패한 구간은 다시 넣고, 프록시가 413을 주면 그 구간을 반으로 나눕니다.
    const queue = [];
    for (let offset = 0; offset < file.size; offset += chunkSize) {
        queue.push([offset, Math.min(offset + chunkSize, file.size)]);
    }
    let sent = 0;
    let failures = 0;
    let error = null;

    async function send(start, end) {
        let res;
        try {
            res = await fetch(`/api/admin/import/uploads/${upload.id}?offset=${start}`, {
                method: "PUT",
                headers: { "Content-Type": "application/octet-stream" },
                body: file.slice(start, end),
            });
        } catch (e) {
            // 연결이 끊기면 잠시 뒤 그 구간을 다시 보냅니다. 큰 요청을 프록시가 끊는 경우도 있어 조각을 줄입니다.
            chunkSize = Math.max(MIN_CHUNK, chunkSize / 2);
            if (++failures > MAX_FAILURES) throw new Error("연결이 계속 끊깁니다. 다시 시도하세요.");
            await sleep(1000 * Math.min(30, 2 ** failures));
            queue.push(...split(start, end));
            return;
        }
        if (res.status === 413 && end - start > MIN_CHUNK) {
            chunkSize = Math.max(MIN_CHUNK, Math.min(chunkSize, (end - start) / 2));
            queue.push(...split(start, end));
            return;
        }
        if (!res.ok) {
            if (res.status >= 500 && ++failures <= MAX_FAILURES) {
                await sleep(1000 * Math.min(30, 2 ** failures));
                queue.push([start, end]);
                return;
            }
            throw new Error(res.status === 413 ? "프록시가 업로드를 막습니다. 요청 크기 제한을 1MB 이상으로 올리세요." : await detail(res));
        }
        failures = 0;
        await res.json();
        sent += end - start;
        progress(file, sent, index, count);
    }

    function split(start, end) {
        const out = [];
        for (let s = start; s < end; s += chunkSize) out.push([s, Math.min(s + chunkSize, end)]);
        return out;
    }

    async function worker() {
        while (!error) {
            if (cancelled) { error = new Error("취소했습니다."); break; }
            const range = queue.shift();
            if (!range) {
                // 다른 조각이 실패해 다시 들어올 수 있으므로 모두 끝날 때까지 기다립니다.
                if (active === 0) break;
                await sleep(100);
                continue;
            }
            active++;
            try {
                await send(...range);
            } catch (e) {
                error = e;
            } finally {
                active--;
            }
        }
    }

    let active = 0;
    await Promise.all(Array.from({ length: PARALLEL }, worker));
    if (error) throw error;
    currentUpload = null;
    return upload.id;
}

// rar 분할 압축의 볼륨(이름.partN.rar, 또는 이름.rar·이름.rNN)은 묶음별로 모아 함께 올립니다(서버 rar.py와 같은 규칙).
function rarKey(name) {
    let m = /^(.*)\.part(\d+)\.rar$/i.exec(name);
    if (m) return "part:" + m[1].toLowerCase();
    m = /^(.*)\.(rar|r\d\d)$/i.exec(name);
    return m ? "old:" + m[1].toLowerCase() : null;
}

function uploadGroups(files) {
    const groups = new Map();
    for (const file of files) {
        const key = rarKey(file.name) ?? Symbol();
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(file);
    }
    return [...groups.values()];
}

async function uploadGroup(group, start, count) {
    const ids = [];
    try {
        for (const [i, file] of group.entries()) {
            progress(file, 0, start + i, count);
            ids.push(await uploadFile(file, start + i, count));
        }
        return await (ids.length === 1
            ? postJson(`/api/admin/import/uploads/${ids[0]}/finish`)
            : postJson("/api/admin/import/uploads/finish", { ids }));
    } catch (err) {
        for (const id of [...ids, currentUpload].filter(Boolean)) {
            fetch(`/api/admin/import/uploads/${id}`, { method: "DELETE" });
        }
        currentUpload = null;
        throw err;
    }
}

function busy(on) {
    form.querySelectorAll("input, button[type=submit]").forEach((el) => (el.disabled = on));
    scan.disabled = on;
    cancel.classList.toggle("d-none", !on);
    state.classList.toggle("d-none", !on);
}

form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const files = [...document.getElementById("files").files];
    if (!files.length) return;
    cancelled = false;
    busy(true);
    const errors = [];
    let start = 0;
    for (const group of uploadGroups(files)) {
        try {
            await uploadGroup(group, start, files.length);
            refreshJobs();
        } catch (err) {
            errors.push(`${group.map((f) => f.name).join(", ")}: ${err.message}`);
            if (cancelled) break;
        }
        start += group.length;
    }
    busy(false);
    form.reset();
    refreshJobs();
    if (errors.length) ui.error("업로드하지 못한 파일이 있습니다.\n" + errors.join("\n"));
    else ui.toast("다 올렸습니다. 검토 대기에 푸는 일은 서버가 이어서 합니다.");
});

cancel.addEventListener("click", () => { cancelled = true; });

scan.addEventListener("click", async () => {
    scan.disabled = true;
    try {
        await postJson("/api/admin/import/tmp");
    } catch (err) {
        ui.error(err.message);
    } finally {
        scan.disabled = false;
        refreshJobs();
    }
});

async function setSpeed(job, slow, button) {
    button.disabled = true;
    try {
        const res = await fetch(`/api/admin/import/jobs/${job.id}/speed`, {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ slow }),
        });
        if (!res.ok) throw new Error(await detail(res));
    } catch (err) {
        ui.error(err.message);
    } finally {
        refreshJobs();
    }
}

// 에셋 누락(staging._missing_assets) 한 줄. 없으면 "".
const MISSING_KINDS = { sound: "키음", bga: "BGA", image: "이미지" };
function missingText(missing) {
    if (!missing) return "";
    return Object.entries(missing)
        .map(([kind, v]) => `${MISSING_KINDS[kind] || kind} ${v.count}개(${v.examples.join(", ")}${v.count > v.examples.length ? " …" : ""})`)
        .join(" · ");
}

function songLine(song) {
    const li = document.createElement("li");
    const name = document.createElement("code");
    name.textContent = song.folder;
    li.append(name, " ");
    const badge = document.createElement("span");
    if (song.error) {
        badge.className = "badge text-bg-danger";
        badge.textContent = "실패";
        li.append(badge, " " + song.error);
    } else if (song.staged) {
        badge.className = "badge text-bg-info";
        badge.textContent = "검토 대기";
        li.append(badge, ` 차트 ${song.charts}개`);
    } else if (song.skipped === "admin") {
        badge.className = "badge text-bg-secondary";
        badge.textContent = "제외";
        li.append(badge, " 검토에서 제외해 넣지 않았습니다.");
    } else if (song.skipped === "unused") {
        badge.className = "badge text-bg-warning";
        badge.textContent = `사용 중지 곡 #${song.song_id}`;
        li.append(badge, " 사용 중지한 곡이라 가져오지 않았습니다. 다시 쓰려면 사용 중지 목록에서 복원하세요.");
    } else {
        badge.className = song.new_song ? "badge text-bg-success" : "badge text-bg-secondary";
        badge.textContent = song.new_song ? `새 곡 #${song.song_id}` : `기존 곡 #${song.song_id}`;
        li.append(badge, ` 차트 ${song.charts}개 중 새 차트 ${song.new_charts}개`);
        if (song.added_files) li.append(`, 기존 곡에 파일 ${song.added_files.length}개 추가`);
        if (song.similar_files) li.append(`, 내용이 달라도 같은 소재로 본 파일 ${song.similar_files.length}개(품질이 좋은 쪽 유지, 새 파일로 바꿈 ${(song.replaced_files || []).length}개)`);
        if (song.resolved_files) {
            const picked = Object.values(song.resolved_files);
            li.append(`, 충돌 파일 고른 대로 처리(새 파일로 바꿈 ${picked.filter((v) => v === "new").length}개, 기존 유지 ${picked.filter((v) => v === "old").length}개)`);
        }
        if (song.kept_charts) li.append(`, 내용이 다른 같은 이름 차트 ${song.kept_charts.length}개는 차트로만 등록(곡 파일은 기존 유지)`);
        if (song.missing_assets) {
            const miss = document.createElement("span");
            miss.className = "text-warning-emphasis";
            miss.textContent = ` · 없는 에셋: ${missingText(song.missing_assets)}`;
            li.append(miss);
        }
        if (song.conflicts) {
            const warn = document.createElement("span");
            warn.className = "text-warning-emphasis";
            warn.textContent = ` · 내용이 달라 넣지 않은 파일(기존 유지, 폴더는 남김): ${song.conflicts.join(", ")}`;
            li.append(warn);
        }
    }
    return li;
}

// 곡 결과의 수준: failed, skipped, conflict, new, added, same
function songLevel(song) {
    if (song.error) return "failed";
    if (song.staged) return "staged";
    if (song.skipped) return "skipped";
    if (song.conflicts && song.conflicts.length) return "conflict";
    if (song.new_song) return "new";
    if (song.new_charts || (song.added_files && song.added_files.length) || song.resolved_files) return "added";
    return "same";
}

const filterLevel = document.getElementById("filter-level");
const filterText = document.getElementById("filter-text");

function filtering() { return Boolean(filterLevel.value || filterText.value.trim()); }

function matches(song) {
    if (filterLevel.value && songLevel(song) !== filterLevel.value) return false;
    const q = filterText.value.trim().toLowerCase();
    if (!q) return true;
    const text = [song.folder, song.error, song.song_id, ...(song.conflicts || []), ...(song.added_files || []), ...(song.similar_files || []), song.missing_assets ? "에셋 누락 " + missingText(song.missing_assets) : ""].join("\n");
    return text.toLowerCase().includes(q);
}

function songList(songs, summary, open) {
    const details = document.createElement("details");
    details.open = open;
    const s = document.createElement("summary");
    s.className = "small";
    s.textContent = summary;
    const ul = document.createElement("ul");
    ul.className = "small mb-0";
    songs.forEach((song) => ul.append(songLine(song)));
    details.append(s, ul);
    return details;
}

function jobCard(job) {
    const card = document.createElement("div");
    card.className = "card mb-2";
    const body = document.createElement("div");
    body.className = "card-body py-2";
    const title = document.createElement("div");
    const name = document.createElement("strong");
    const commitJob = job.kind === "commit";
    name.textContent = (commitJob ? "commit · " : "") + (job.kind === "tmp" ? "var/tmp" : job.name);
    const badge = document.createElement("span");
    badge.className = "badge ms-2 " + ({ running: "text-bg-primary", done: "text-bg-success", failed: "text-bg-danger" })[job.status];
    badge.textContent = ({ running: commitJob ? "등록 중" : "푸는 중", done: "완료", failed: "실패" })[job.status];
    title.append(name, badge);
    if (job.resumed) {
        const resumed = document.createElement("span");
        resumed.className = "badge ms-1 text-bg-warning";
        resumed.textContent = "서버 재시작 후 이어서";
        title.append(resumed);
    }
    if (!commitJob && job.stage_id && stageIds.has(job.stage_id)) {
        const review = document.createElement("button");
        review.type = "button";
        review.className = "btn btn-sm btn-outline-primary ms-2 py-0";
        review.textContent = "검토하기";
        review.addEventListener("click", () => openStage(job.stage_id));
        title.append(review);
    }
    if (job.slow) {
        const slow = document.createElement("span");
        slow.className = "badge ms-1 text-bg-secondary";
        slow.textContent = job.status === "running" && job.resting ? "천천히 · 쉬는 중" : "천천히";
        title.append(slow);
    }
    if (job.status === "running") {
        const speed = document.createElement("button");
        speed.type = "button";
        speed.className = "btn btn-sm btn-outline-secondary ms-2 py-0";
        speed.textContent = job.slow ? "보통 속도로" : "천천히 진행";
        speed.addEventListener("click", () => setSpeed(job, !job.slow, speed));
        title.append(speed);
    }
    body.append(title);

    const failed = job.songs.filter((s) => s.error);
    const skipped = job.songs.filter((s) => songLevel(s) === "skipped");
    const ok = job.songs.length - failed.length - skipped.length;
    const conflicts = job.songs.filter((s) => songLevel(s) === "conflict").length;
    const line = document.createElement("div");
    line.className = "small";
    if (job.total === null) line.textContent = "곡을 찾는 중…";
    else if (commitJob) line.textContent = `${job.done}건 처리(곡 ${job.total}개) · 성공 ${ok} · 충돌 ${conflicts} · 건너뜀 ${skipped.length} · 실패 ${failed.length}`;
    else line.textContent = `${job.done} / ${job.total}곡 · 검토 대기에 넣음 ${ok} · 실패 ${failed.length}`;
    body.append(line);
    if (job.status === "running" && job.total) {
        const p = document.createElement("div");
        p.className = "progress my-1";
        p.style.height = "6px";
        const b = document.createElement("div");
        b.className = "progress-bar";
        b.style.width = `${Math.floor((job.done / job.total) * 100)}%`;
        p.append(b);
        body.append(p);
    }
    if (job.error) {
        const err = document.createElement("div");
        err.className = "text-danger small";
        err.textContent = job.error;
        body.append(err);
    }
    if (filtering()) {
        const hits = job.songs.filter(matches);
        if (hits.length) body.append(songList(hits, `필터에 맞는 ${hits.length}곡`, true));
        else body.append(Object.assign(document.createElement("div"), { className: "small text-muted", textContent: "필터에 맞는 곡이 없습니다." }));
    } else {
        if (failed.length) body.append(songList(failed, `실패 ${failed.length}곡`, true));
        if (skipped.length) body.append(songList(skipped, `사용 중지로 건너뜀 ${skipped.length}곡`, false));
        if (ok) body.append(songList(job.songs.filter((s) => !s.error && !s.skipped), `${commitJob ? "성공" : "검토 대기에 넣은"} ${ok}곡`, false));
    }
    card.append(body);
    return card;
}

let lastJobs = [];
let timer = null;
async function refreshJobs() {
    clearTimeout(timer);
    let jobs;
    try {
        const res = await fetch("/api/admin/import/jobs");
        if (!res.ok) return;
        jobs = await res.json();
    } catch {
        timer = setTimeout(refreshJobs, 5000);
        return;
    }
    // 작업이 끝나면 검토 대기 목록과 열어 둔 묶음을 새로 읽습니다.
    const finished = jobs.some((j) => j.status !== "running" && lastJobs.some((o) => o.id === j.id && o.status === "running"));
    lastJobs = jobs;
    renderJobs();
    if (finished || !stagesLoaded) {
        loadStages();
        if (currentStage && finished) loadStage(stagePage);
    }
    if (jobs.some((j) => j.status === "running")) timer = setTimeout(refreshJobs, 2000);
}

// 맨 위 작업 막대: 돌고 있는 작업 요약(아래 "작업 기록"으로 이동)
function renderBanner(jobs) {
    const banner = document.getElementById("job-banner");
    const running = jobs.filter((j) => j.status === "running");
    banner.classList.toggle("d-none", !running.length);
    if (!running.length) return;
    banner.replaceChildren(...running.map((job) => {
        const line = document.createElement("div");
        line.className = "d-flex flex-wrap align-items-center gap-2";
        const name = job.kind === "tmp" ? "var/tmp" : job.name;
        const failed = job.songs.filter((s) => s.error).length;
        const text = `${job.kind === "commit" ? "commit 중" : "푸는 중"} · ${name}` +
            (job.total ? ` ${job.done}/${job.total}` : " (곡을 찾는 중)") + (job.slow ? " · 천천히" : "") + (failed ? ` · 실패 ${failed}` : "");
        line.append(Object.assign(document.createElement("span"), { className: "text-break", textContent: text }));
        if (job.total) {
            const p = document.createElement("div");
            p.className = "progress admin-progress-thin flex-grow-1";
            const b = document.createElement("div");
            b.className = "progress-bar";
            b.style.width = `${Math.floor((job.done / job.total) * 100)}%`;
            p.append(b);
            line.append(p);
        }
        line.append(Object.assign(document.createElement("a"), { href: "#jobs-section", className: "ms-auto", textContent: "자세히" }));
        return line;
    }));
}

function renderJobs() {
    const jobs = lastJobs;
    renderBanner(jobs);
    const box = document.getElementById("jobs");
    // 펼쳐 둔 목록은 새로 그려도 유지합니다.
    const opened = new Set([...box.querySelectorAll("details[open]")].map((d) => d.dataset.key));
    box.replaceChildren(...jobs.map(jobCard));
    box.querySelectorAll(".card").forEach((card, i) => {
        card.querySelectorAll("details").forEach((d, j) => {
            d.dataset.key = `${jobs[i].id}:${j}`;
            if (opened.has(d.dataset.key)) d.open = true;
        });
    });
    if (!jobs.length) box.innerHTML = '<p class="text-muted small">작업이 없습니다.</p>';
}

// 필터는 받은 목록을 다시 그리기만 합니다(서버에 다시 묻지 않음).
filterLevel.addEventListener("change", renderJobs);
filterText.addEventListener("input", renderJobs);

// ---- 검토 대기(staged) ----
let stagesLoaded = false;
let stageIds = new Set();  // 남아 있는 묶음(작업의 "검토하기" 버튼)
let currentStage = null;  // 열어 둔 묶음(한 쪽 곡 포함)
let stagePage = 1;
const stageCard = document.getElementById("stage");
const stageShow = document.getElementById("stage-show");
const stageQ = document.getElementById("stage-q");
const stageSort = document.getElementById("stage-sort");
const FIELD = { title: "이름", artist: "작곡가", bpm: "BPM", genre: "장르" };
const SUGGESTION = {
    new: ["새 곡", "text-bg-success"],
    add: ["기존 곡에 추가", "text-bg-secondary"],
    ambiguous: ["여러 곡과 겹침", "text-bg-warning"],
    unused: ["사용 중지 곡과 겹침", "text-bg-danger"],
    similar: ["비슷한 곡 있음", "text-bg-info"],
};

function stageCounts(stage) {
    const c = stage.counts;
    return `곡 ${stage.units}개 · 채보 ${stage.charts}개 · ${size(stage.size)} · 새 곡 ${c.new} · 추가 ${c.add} · 여러 곡과 겹침 ${c.ambiguous} · 사용 중지 곡 ${c.unused} · 비슷한 곡 ${c.similar} · 대상 바꿈 ${c.changed} · 제외 ${c.skip}` +
        (c.failed ? ` · 등록 불가·commit 실패 ${c.failed}` : "") +
        (c.missing ? ` · 에셋 누락 ${c.missing}` : "");
}

async function loadCache() {
    const res = await fetch("/api/admin/import/cache");
    if (!res.ok) return;
    const c = await res.json();
    const el = document.getElementById("cache-usage");
    el.textContent = `임포트 캐시: ${size(c.used)} / ${size(c.max)} 사용`;
    el.classList.toggle("d-none", !c.enabled);
}

async function loadStages() {
    stagesLoaded = true;
    const res = await fetch("/api/admin/import/stages");
    if (!res.ok) return;
    const stages = await res.json();
    loadCache();
    stageIds = new Set(stages.map((s) => s.id));
    renderJobs();
    const box = document.getElementById("stages");
    if (!stages.length) {
        box.innerHTML = '<p class="text-muted small">검토할 묶음이 없습니다.</p>';
    } else {
        box.replaceChildren(...stages.map((stage) => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "list-group-item list-group-item-action small" + (currentStage?.id === stage.id ? " active" : "");
            const title = document.createElement("strong");
            title.textContent = stage.name;
            const status = document.createElement("span");
            status.className = "badge ms-2 " + (stage.status === "ready" ? "text-bg-info" : "text-bg-primary");
            status.textContent = ({ ready: "검토 대기", staging: "푸는 중", committing: "등록 중" })[stage.status];
            const meta = document.createElement("div");
            const c = stage.counts;
            meta.textContent = `곡 ${stage.units}개 · ${size(stage.size)} · ${new Date(stage.created_at * 1000).toLocaleString()}`;
            if (c.attention) meta.append(" · ", Object.assign(document.createElement("span"), { className: "fw-semibold", textContent: `처리 필요 ${c.attention}` }));
            btn.append(title, status);
            if (stage.cached) {
                const cached = document.createElement("span");
                cached.className = "badge ms-1 text-bg-light border";
                cached.textContent = "캐시";
                btn.append(cached);
            }
            btn.append(meta);
            btn.addEventListener("click", () => openStage(stage.id));
            return btn;
        }));
        box.classList.add("list-group");
    }
    if (currentStage && !stages.some((s) => s.id === currentStage.id)) {
        currentStage = null;
        stageCard.classList.add("d-none");
    }
}

function openStage(id) {
    currentStage = { id };
    stageShow.value = "";
    stageSort.value = "";
    stageQ.value = "";
    loadStage(1).then(() => stageCard.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    loadStages();
}

async function loadStage(page = 1) {
    if (!currentStage) return;
    const params = new URLSearchParams({ page, show: stageShow.value, q: stageQ.value.trim(), sort: stageSort.value });
    const res = await fetch(`/api/admin/import/stages/${currentStage.id}?${params}`);
    if (res.status === 404) { currentStage = null; stageCard.classList.add("d-none"); loadStages(); return; }
    if (!res.ok) { ui.error(await detail(res)); return; }
    const stage = await res.json();
    currentStage = stage;
    stagePage = stage.page;
    document.getElementById("stage-title").textContent = stage.name;
    const analyzed = stage.analyzed_at ? ` · 판정 ${new Date(stage.analyzed_at * 1000).toLocaleString()}` : "";
    document.getElementById("stage-meta").textContent = stageCounts(stage) + analyzed;
    document.getElementById("stage-error").textContent = stage.error || (stage.status !== "ready" ? "작업 중이라 바꿀 수 없습니다. 끝나면 새로 읽습니다." : "");
    const locked = stage.status !== "ready";
    for (const id of ["stage-analyze", "stage-commit", "stage-discard"]) document.getElementById(id).disabled = locked;
    renderChips(stage);
    renderCommitBar(stage);
    const rows = document.getElementById("unit-rows");
    rows.replaceChildren(...stage.items.flatMap((unit) => unitRows(stage, unit, locked)));
    document.getElementById("unit-empty").classList.toggle("d-none", stage.items.length > 0);
    renderPager(document.getElementById("unit-pager"), stage, loadStage);
    stageCard.classList.remove("d-none");
    if (locked) { clearTimeout(timer); timer = setTimeout(refreshJobs, 2000); }
}

// 판정 거르기 칩. 처리 필요를 맨 앞에 두고, 0개인 칩은 숨깁니다(지금 고른 칩은 남김).
const CHIPS = [
    ["attention", "처리 필요", "danger"], ["", "전체", "secondary"], ["new", "새 곡", "success"], ["add", "기존 곡에 추가", "secondary"],
    ["ambiguous", "여러 곡과 겹침", "warning"], ["unused", "사용 중지 곡과 겹침", "danger"], ["similar", "비슷한 곡", "info"],
    ["missing", "에셋 누락", "warning"], ["changed", "대상 바꿈", "primary"], ["failed", "등록 불가·실패", "danger"],
];
function renderChips(stage) {
    const box = document.getElementById("stage-chips");
    const c = stage.counts;
    box.replaceChildren(...CHIPS.filter(([key]) => key === "" || c[key] || stageShow.value === key).map(([key, text, color]) => {
        const btn = document.createElement("button");
        btn.type = "button";
        const on = stageShow.value === key;
        btn.className = `btn btn-sm ${on ? `btn-${color}` : `btn-outline-${color}`}`;
        btn.setAttribute("aria-pressed", on);
        btn.textContent = `${text} ${key === "" ? stage.units : c[key]}`;
        btn.addEventListener("click", () => { stageShow.value = key; loadStage(1); });
        return btn;
    }));
}

// 아래 고정 commit 막대: 누르면 무엇이 몇 곡 들어가는지
function renderCommitBar(stage) {
    const c = stage.counts;
    const going = stage.units - c.skip;
    const summary = document.getElementById("commit-summary");
    summary.replaceChildren(`commit하면 ${going}곡 등록 시도 · 새 곡 ${c.new} · 기존 곡에 추가 ${c.add} · 제외 ${c.skip}`);
    if (c.attention) {
        const warn = Object.assign(document.createElement("button"), { type: "button", className: "btn btn-link btn-sm p-0 ms-2 text-danger align-baseline", textContent: `처리 필요 ${c.attention}곡 먼저 보기` });
        warn.addEventListener("click", () => { stageShow.value = "attention"; loadStage(1); });
        summary.append(warn);
    }
    document.getElementById("stage-commit").textContent = `commit ${going}곡`;
}

function songName(stage, id) {
    const folder = stage.songs[String(id)];
    return folder === undefined ? `#${id}` : `#${id} ${folder}`;
}

// 기존 곡 고르기: 폴더명·채보 파일명·번호로 검색하는 작은 목록. 검색어가 없으면 판정에 나온 곡(suggested)을 먼저 보여줍니다.
function songPicker(stage, suggested, onPick) {
    const box = document.createElement("div");
    box.className = "w-100";
    const input = document.createElement("input");
    input.type = "search";
    input.className = "form-control form-control-sm";
    input.placeholder = "곡 검색(폴더명, 채보 파일명, 번호)";
    input.setAttribute("aria-label", "넣을 곡 검색");
    const list = document.createElement("div");
    list.className = "list-group list-group-flush border rounded mt-1 overflow-auto";
    list.style.maxHeight = "12rem";
    const fill = (songs, empty) => {
        list.replaceChildren();
        for (const song of songs) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "list-group-item list-group-item-action py-1 small text-break";
            btn.textContent = `#${song.id} ${song.folder || "(이름 없음)"}` + (song.charts !== undefined ? ` · 차트 ${song.charts}개` : "");
            btn.addEventListener("click", () => onPick(song.id));
            list.append(btn);
        }
        if (!songs.length) list.append(Object.assign(document.createElement("div"), { className: "list-group-item py-1 small text-muted", textContent: empty }));
    };
    const showSuggested = () => fill(
        suggested.map((id) => ({ id, folder: stage.songs[String(id)] })),
        "검색어를 입력하세요.",
    );
    let timer = null;
    let seq = 0;
    input.addEventListener("input", () => {
        clearTimeout(timer);
        const q = input.value.trim();
        if (!q) { showSuggested(); return; }
        timer = setTimeout(async () => {
            const mine = ++seq;
            const res = await fetch(`/api/admin/songs?${new URLSearchParams({ q, page: 1 })}`);
            if (mine !== seq) return;  // 더 새 검색이 있으면 버립니다.
            if (!res.ok) { fill([], "검색하지 못했습니다."); return; }
            const data = await res.json();
            fill(data.items, "찾는 곡이 없습니다.");
        }, 250);
    });
    input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); list.querySelector("button")?.click(); }
        if (e.key === "Escape") box.remove();
    });
    showSuggested();
    box.append(input, list);
    setTimeout(() => input.focus(), 0);
    return box;
}

// 대상 고르기: auto/new/skip, 곡 번호. inherit면 "곡 설정 따름"(null)도 있습니다. suggested는 고를 때 먼저 보일 곡 번호.
function targetControl(stage, value, onChange, { inherit = false, locked = false, suggested = [] } = {}) {
    const wrap = document.createElement("div");
    wrap.className = "d-flex gap-1 align-items-center flex-wrap";
    const select = document.createElement("select");
    select.className = "form-select form-select-sm w-auto";
    select.disabled = locked;
    const options = [...(inherit ? [["inherit", "곡 설정 따름"]] : []), ["auto", "자동(판정대로)"], ["new", "새 곡"], ["song", "기존 곡에 추가…"], ["skip", "제외"]];
    for (const [v, text] of options) select.append(new Option(text, v));
    const kind = value === null ? "inherit" : typeof value === "number" ? "song" : value;
    select.value = kind;
    const name = document.createElement("span");
    name.className = "text-muted text-break";
    if (typeof value === "number") name.textContent = songName(stage, value);
    const change = document.createElement("button");
    change.type = "button";
    change.className = "btn btn-link btn-sm p-0" + (kind === "song" ? "" : " d-none");
    change.textContent = "다른 곡 고르기";
    change.disabled = locked;
    let picker = null;
    const openPicker = () => {
        if (picker?.isConnected) { picker.querySelector("input").focus(); return; }
        picker = songPicker(stage, suggested, (id) => { picker.remove(); onChange(id); });
        wrap.append(picker);
    };
    change.addEventListener("click", openPicker);
    select.addEventListener("change", () => {
        if (select.value === "song") { openPicker(); return; }
        picker?.remove();
        onChange(select.value === "inherit" ? null : select.value);
    });
    wrap.append(select, name, change);
    return wrap;
}

function suggestionCell(stage, unit) {
    const td = document.createElement("td");
    const s = unit.suggestion;
    if (!s) { td.textContent = "-"; return td; }
    const [text, cls] = SUGGESTION[s.kind];
    const badge = document.createElement("span");
    badge.className = "badge " + cls;
    badge.textContent = text;
    td.append(badge);
    const ids = s.kind === "unused" ? [s.deleted] : s.songs;
    if (ids.length) {
        const div = document.createElement("div");
        div.className = "text-muted text-break";
        div.textContent = s.kind === "unused" ? `사용 중지 #${s.deleted}`
            : s.kind === "similar" ? ids.map((id) => `${songName(stage, id)} (${similarReason(s, id)})`).join(", ")
            : ids.map((id) => songName(stage, id)).join(", ");
        td.append(div);
    }
    if (s.folder) {
        // 폴더 단위 판정: 같은 이름 폴더의 곡에 더하거나, 그런 곡이 없으면 새 곡(다른 폴더의 곡에는 자동으로 합치지 않음)
        const div = document.createElement("div");
        div.className = "small";
        div.textContent = s.hold ? `보류: ${s.hold}`
            : s.folder.length ? `자동: ${songName(stage, s.folder[0])}에 추가 (같은 이름 폴더)`
            : s.songs.length ? "자동: 새 곡 (다른 폴더의 곡에는 자동으로 합치지 않음, 같은 곡이면 곡 번호 지정)" : "";
        if (div.textContent) td.append(div);
    } else if (s.kind === "similar") {
        // 겹치는 채보는 없고 키음·이름·작곡가·BPM·장르가 비슷한 곡만 있을 때 "자동"이 하는 일
        const div = document.createElement("div");
        div.className = "small";
        const top = String(s.songs[0]);
        const why = s.complete ? "키음이 다 있는 곡, 중복 의심만 표시"
            : s.sounds?.[top] < 1 ? "맨 앞 곡에도 없는 키음이 있음"
            : (s.matches[top] || []).length < 2 ? "맨 앞 곡과 같은 항목이 하나뿐" : "맨 앞 곡이 여럿";
        div.textContent = s.merge ? `자동: ${songName(stage, s.merge)}에 추가 (가장 비슷함)` : `자동: 새 곡 (${why})`;
        td.append(div);
    }
    return td;
}

// 비슷한 곡인 이유: 같은 항목과, 곡에 없는 키음이 있으면 그 곡에 있는 비율
function similarReason(s, id) {
    const parts = (s.matches[String(id)] || []).map((f) => FIELD[f]);
    const rate = s.sounds?.[String(id)];
    if (rate !== undefined) parts.push(`키음 ${Math.round(rate * 100)}%`);
    return parts.join("·");
}

function chartStatus(stage, chart) {
    if (chart.deleted) return `사용 중지 #${chart.deleted}의 채보`;
    if (chart.song_id) return `${songName(stage, chart.song_id)}에 있음`;
    return "새 채보";
}

async function saveUnit(unit, target, charts) {
    const res = await fetch(`/api/admin/import/stages/${currentStage.id}/units/${unit.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target, charts }),
    });
    if (!res.ok) ui.error(await detail(res));
    await loadStage(stagePage);
    loadStages();
}

function unitRows(stage, unit, locked) {
    const tr = document.createElement("tr");
    const folder = document.createElement("td");
    folder.className = "text-break";
    const code = document.createElement("code");
    code.textContent = unit.folder;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "btn btn-link btn-sm p-0 ms-1 align-baseline";
    const chartChanged = unit.charts.some((c) => c.target !== null);
    toggle.textContent = `채보 ${unit.charts.length}개${chartChanged ? " · 채보별 지정" : ""} · 파일 보기 ▾`;
    // 등록 전 곡 파일을 내려받아 확인합니다(인코딩 오류 곡은 고친 뒤 다시 올림).
    const download = document.createElement("a");
    download.className = "btn btn-link btn-sm p-0 ms-2 align-baseline";
    download.href = `/api/admin/import/stages/${stage.id}/units/${unit.id}/zip`;
    download.textContent = "내려받기";
    folder.append(code, toggle, download);
    // 병합 충돌 파일을 비교해 고르는 창(admin_conflicts.js)
    const resolve = typeof conflictButton === "function" ? conflictButton(stage, unit) : null;
    if (resolve) folder.append(resolve);
    if (unit.error) {
        const err = document.createElement("div");
        err.className = "text-danger";
        err.textContent = `등록 불가(내려받아 고친 뒤 다시 올리세요. 제외로 두면 commit 때 묶음에서 빠집니다): ${unit.error}`;
        folder.append(err);
    }
    if (unit.missing) {
        const miss = document.createElement("div");
        miss.className = "text-warning-emphasis";
        miss.textContent = `차트가 쓰는데 없는 에셋(넣는 데는 문제없음, 차분이면 기존 곡에서 채움): ${missingText(unit.missing)}`;
        folder.append(miss);
    }
    if (unit.result) {
        const warn = document.createElement("div");
        warn.className = unit.result.error ? "text-danger" : "text-warning-emphasis";
        const parts = [];
        if (unit.result.error) parts.push(`지난 commit 실패: ${unit.result.error}`);
        if (unit.result.conflicts.length) parts.push(`내용이 달라 넣지 않은 파일(기존 유지): ${unit.result.conflicts.join(", ")}`);
        const held = unit.result.render_held || [];
        if (held.length) parts.push(`병합하면 다른 소리로 울려 넣지 않은 채보(충돌 키음을 새 파일로 고르거나 채보를 새 곡으로): ${held.map((h) => `${h.chart} (일치율 ${h.score})`).join(", ")}`);
        warn.textContent = parts.join(" · ");
        folder.append(warn);
    }
    const target = document.createElement("td");
    const suggested = unit.suggestion?.songs || [];
    const merge = unit.suggestion?.merge;
    if (Number.isInteger(merge) && !suggested.includes(merge)) suggested.unshift(merge);
    target.append(targetControl(stage, unit.target, (v) => saveUnit(unit, v, null), { locked, suggested }));
    const sz = document.createElement("td");
    sz.className = "text-end text-nowrap";
    sz.textContent = `${size(unit.size)} · 파일 ${unit.files}개`;
    tr.append(folder, suggestionCell(stage, unit), target, sz);

    const sub = document.createElement("tr");
    sub.className = chartChanged ? "" : "d-none";
    const td = document.createElement("td");
    td.colSpan = 4;
    const ul = document.createElement("ul");
    ul.className = "list-unstyled ms-3 mb-0";
    for (const chart of unit.charts) {
        const li = document.createElement("li");
        li.className = "d-flex gap-2 align-items-center flex-wrap py-1";
        const name = document.createElement("code");
        name.textContent = chart.path;
        const st = document.createElement("span");
        st.className = chart.error ? "text-danger" : "text-muted";
        st.textContent = chart.error || chartStatus(stage, chart);
        const meta = document.createElement("span");
        meta.className = "small text-break";
        meta.textContent = [chart.title, chart.artist, chart.bpm && `BPM ${chart.bpm}`, chart.genre].filter(Boolean).join(" / ");
        li.append(name, meta, st, targetControl(stage, chart.target, (v) => saveUnit(unit, unit.target, { [chart.path]: v }), { inherit: true, locked, suggested: chart.song_id ? [chart.song_id] : suggested }));
        ul.append(li);
    }
    td.append(ul);
    // 채보 외 파일(키음·BGA·이미지 등). 펼칠 때 한 번 읽습니다.
    const others = unit.files - unit.charts.length;
    const files = document.createElement("details");
    files.className = "ms-3 mt-1 small";
    const fsum = document.createElement("summary");
    fsum.textContent = `채보 외 파일 ${others}개`;
    const flist = document.createElement("ul");
    flist.className = "list-unstyled ms-3 mb-0 overflow-auto";
    flist.style.maxHeight = "16rem";
    files.append(fsum, flist);
    files.addEventListener("toggle", async () => {
        if (!files.open || files.dataset.loaded) return;
        files.dataset.loaded = "1";
        flist.textContent = "읽는 중…";
        const res = await fetch(`/api/admin/import/stages/${stage.id}/units/${unit.id}/files`);
        if (!res.ok) { flist.textContent = await detail(res); delete files.dataset.loaded; return; }
        const items = await res.json();
        if (!items.length) { flist.textContent = "없음"; return; }
        flist.replaceChildren(...items.map((f) => {
            const li = document.createElement("li");
            const code = document.createElement("code");
            code.textContent = f.path;
            li.append(code, ` ${size(f.size)}`);
            return li;
        }));
    });
    if (others > 0) td.append(files);
    sub.append(td);
    toggle.addEventListener("click", () => sub.classList.toggle("d-none"));
    return [tr, sub];
}

stageShow.addEventListener("change", () => loadStage(1));
stageSort.addEventListener("change", () => loadStage(1));
let stageQTimer = null;
stageQ.addEventListener("input", () => { clearTimeout(stageQTimer); stageQTimer = setTimeout(() => loadStage(1), 300); });

document.getElementById("stage-analyze").addEventListener("click", async (e) => {
    e.target.disabled = true;
    try {
        await postJson(`/api/admin/import/stages/${currentStage.id}/analyze`);
    } catch (err) {
        ui.error(err.message);
    }
    await loadStage(stagePage);
    loadStages();
});

document.getElementById("stage-commit").addEventListener("click", async () => {
    const stage = currentStage;
    const c = stage.counts;
    let msg = `${stage.name}의 곡 ${stage.units - c.skip}개를 지정한 대로 등록합니다(제외 ${c.skip}개).`;
    if (c.attention) msg += `\n처리 필요로 표시한 곡 ${c.attention}개는 확인하지 않았다면 실패나 충돌로 남을 수 있습니다.`;
    if (c.ambiguous) msg += `\n여러 곡과 겹치는 곡 ${c.ambiguous}개 중 자동으로 둔 곡은 실패로 남습니다.`;
    if (!await ui.confirm({ title: "commit", body: msg, ok: "commit" })) return;
    try {
        await postJson(`/api/admin/import/stages/${stage.id}/commit?slow=${document.getElementById("slow-commit").checked}`);
        ui.toast("commit을 시작했습니다. 진행 상황은 위 막대에 보입니다.");
    } catch (err) {
        ui.error(err.message);
    }
    await loadStage(stagePage);
    loadStages();
    refreshJobs();
});

document.getElementById("stage-discard").addEventListener("click", async () => {
    const stage = currentStage;
    if (!await ui.confirm({ title: "묶음 폐기", body: `${stage.name}의 곡 ${stage.units}개를 등록하지 않고 버립니다. 풀어 둔 파일은 지워집니다.`, ok: "폐기", danger: true })) return;
    const res = await fetch(`/api/admin/import/stages/${stage.id}`, { method: "DELETE" });
    if (!res.ok) { ui.error(await detail(res)); return; }
    currentStage = null;
    stageCard.classList.add("d-none");
    loadStages();
    ui.toast("묶음을 폐기했습니다.");
});

if (TAB === "import") refreshJobs();
