/* global Zotero, IOUtils, Services, PathUtils, APP_SHUTDOWN */
// Separate plugin ID and private job directories keep the legacy server entirely optional.
const PREFIX = "extensions.zotero.pdf2zhCodex.";
const APP_NAME = "Vellum";
const HASH = "__RUNTIME_HASH__";
const BACKENDS = {
    codex: {
        label: "Codex",
        prefix: "Codex",
        modelPref: "model",
        noticePref: "notice",
        defaultModelLabel: "Codex 默认模型",
        noticeTitle: "使用 Codex 翻译正文",
        noticeBody:
            "插件会在本机筛选英文正文，并通过已登录的 Codex 发送到云端翻译，使用你的账号额度。自动识别可能出错，请确认所选文献允许发送。原文件将保留。",
    },
    antigravity: {
        label: "Antigravity",
        prefix: "Antigravity",
        modelPref: "antigravityModel",
        noticePref: "antigravityNotice",
        defaultModelLabel: "Antigravity 默认模型",
        noticeTitle: "使用 Antigravity 翻译正文",
        noticeBody:
            "插件会在本机筛选英文正文，并通过已登录的 Antigravity CLI（agy）发送到云端翻译，使用你的账号额度。自动识别可能出错，请确认所选文献允许发送。原文件将保留。",
    },
};
const DEFAULT_AGY_MODELS = [
    { slug: "gemini-helium-medium", label: "Gemini Helium (Medium)" },
    { slug: "gemini-helium-high", label: "Gemini Helium (High)" },
    { slug: "gemini-helium-low", label: "Gemini Helium (Low)" },
    { slug: "gemini-4-hydrogen-medium", label: "Gemini Hydrogen (Medium)" },
    { slug: "gemini-4-hydrogen-high", label: "Gemini Hydrogen (High)" },
    { slug: "gemini-4-carbon-medium", label: "Gemini Carbon (Medium)" },
    { slug: "gemini-4-carbon-high", label: "Gemini Carbon (High)" },
    { slug: "gemini-4-neon-low", label: "Gemini Neon (Low)" },
    { slug: "gemini-4-neon-medium", label: "Gemini Neon (Medium)" },
    { slug: "gemini-4-neon-high", label: "Gemini Neon (High)" },
    { slug: "gemini-4-neon-xhigh", label: "Gemini Neon (XHigh)" },
];
const EFFORT_DISPLAY = {
    none: "None",
    minimal: "Minimal",
    low: "Low",
    medium: "Medium",
    high: "High",
    xhigh: "XHigh",
    max: "Max",
    ultra: "Ultra",
    persistent: "Persistent",
};
const GENERATED = /^(?:Codex|Antigravity) · /;
const forms = {
    preview: "范围预览（绿色正文 · 橙色行号）",
    dual: "左右对照",
    mono: "中文单语",
    alternating: "原译交替",
    columns: "双栏裁剪对照",
};
const join = (...parts) => PathUtils.join(...parts);
const base = () => join(PathUtils.profileDir, "pdf2zh-codex");
const token = () => Services.uuid.generateUUID().toString().slice(1, -1);
const exec = (file, args) => Zotero.Utilities.Internal.exec(file, args);
let pluginRoot,
    active,
    probing,
    registrations = [];

function getBackend() {
    const val = Services.prefs.getStringPref(PREFIX + "backend", "codex");
    return val in BACKENDS ? val : "codex";
}

function backendInfo(backend = getBackend()) {
    return BACKENDS[backend in BACKENDS ? backend : "codex"];
}

function install() {}
async function uninstall() {
    if (!active)
        await IOUtils.remove(base(), { recursive: true, ignoreAbsent: true });
}

async function runtime() {
    const target = join(base(), HASH.slice(0, 16));
    if (await IOUtils.exists(join(target, "worker.py"))) return target;
    const temp = join(base(), "unpack-" + token());
    await IOUtils.makeDirectory(temp, { permissions: 0o700 });
    try {
        const archive = join(temp, "runtime.tar.gz");
        const res = await fetch(pluginRoot + "runtime.tar.gz");
        const data = new Uint8Array(await res.arrayBuffer());
        const digest = new Uint8Array(
            await crypto.subtle.digest("SHA-256", data),
        );
        if (
            Array.from(digest, (x) => x.toString(16).padStart(2, "0")).join(
                "",
            ) !== HASH
        )
            throw new Error("内置组件校验失败，请重新安装 XPI。");
        await IOUtils.write(archive, data);
        await exec("/usr/bin/tar", ["-xzf", archive, "-C", temp]);
        await IOUtils.remove(archive);
        await IOUtils.move(temp, target, { noOverwrite: true });
        return target;
    } finally {
        await IOUtils.remove(temp, { recursive: true, ignoreAbsent: true });
    }
}

async function probeBackends() {
    if (probing) return probing;
    probing = (async () => {
        await IOUtils.makeDirectory(base(), {
            permissions: 0o700,
            ignoreExisting: true,
        });
        const root = await runtime();
        const dir = join(base(), "probe-" + token());
        await IOUtils.makeDirectory(dir, { permissions: 0o700 });
        try {
            await IOUtils.writeUTF8(
                join(dir, "job.json"),
                JSON.stringify({ probe: true }),
            );
            await exec(join(root, "bin", "python3.12"), [
                "-I",
                "-B",
                join(root, "worker.py"),
                dir,
            ]);
            const result = JSON.parse(
                await IOUtils.readUTF8(join(dir, "result.json")),
            );
            if (result.status !== "probe" || !result.backends)
                throw new Error(result.message || "检测失败");
            const payload = {
                checkedAt: Date.now(),
                backends: result.backends,
            };
            await IOUtils.writeUTF8(
                join(base(), "cli-status.json"),
                JSON.stringify(payload),
            ).catch(() => {});
            const agyModels = result.backends.antigravity?.models;
            if (Array.isArray(agyModels) && agyModels.length) {
                await IOUtils.writeUTF8(
                    join(base(), "antigravity-models.json"),
                    JSON.stringify(agyModels),
                ).catch(() => {});
            }
            return payload;
        } finally {
            await IOUtils.remove(dir, { recursive: true, ignoreAbsent: true });
        }
    })().finally(() => {
        probing = null;
    });
    return probing;
}

async function processJob(options, source, update, accept) {
    await IOUtils.makeDirectory(base(), {
        permissions: 0o700,
        ignoreExisting: true,
    });
    const started = Date.now();
    const root = await runtime();
    if (active.cancel) throw new Error("已取消。");
    const dir = join(base(), "job-" + token());
    await IOUtils.makeDirectory(dir, { permissions: 0o700 });
    active.dir = dir;
    let timer;
    try {
        if (source) await IOUtils.copy(source, join(dir, "input.pdf"));
        await IOUtils.writeUTF8(join(dir, "job.json"), JSON.stringify(options));
        let last;
        timer = setInterval(async () => {
            try {
                const msg = JSON.parse(
                    await IOUtils.readUTF8(join(dir, "progress.json")),
                ).message;
                if (msg && msg !== last) update((last = msg));
            } catch (_) {
                /* No progress until Python starts. */
            }
        }, 800);
        const launched = Date.now();
        await exec(join(root, "bin", "python3.12"), [
            "-I",
            "-B",
            join(root, "worker.py"),
            dir,
        ]);
        clearInterval(timer);
        const result = JSON.parse(
            await IOUtils.readUTF8(join(dir, "result.json")),
        );
        if (result.status === "error") throw new Error(result.message);
        if (active.cancel) throw new Error("已取消。");
        if (
            options.check &&
            options.backend === "antigravity" &&
            Array.isArray(result.models) &&
            result.models.length
        ) {
            await IOUtils.writeUTF8(
                join(base(), "antigravity-models.json"),
                JSON.stringify(result.models),
            ).catch(() => {});
        }
        const exported = Date.now();
        const info = backendInfo(options.backend);
        if (source) {
            for (const form of options.formats) {
                const name = info.prefix + "-" + form + ".pdf";
                if (!result.files.includes(name))
                    throw new Error("缺少 " + name);
                await accept(join(dir, name), form, result);
            }
        }
        if (result.timings) {
            const end = Date.now();
            const report = {
                ...result.timings,
                backend: options.backend || "codex",
                setup_ms: launched - started,
                worker_ms: exported - launched,
                attach_ms: end - exported,
                total_ms: end - started,
                translated: result.translated,
                numbers: result.numbers,
            };
            await IOUtils.writeUTF8(
                join(base(), "last-timing.json"),
                JSON.stringify(report),
            ).catch(() => {});
        }
        return result;
    } finally {
        clearInterval(timer);
        active.dir = null;
        await IOUtils.remove(dir, { recursive: true, ignoreAbsent: true });
    }
}

async function translateItem(item, formats, backend, update) {
    let att = item.isAttachment()
        ? item
        : item.isRegularItem()
          ? await item.getBestAttachment()
          : null;
    if (
        item.isRegularItem() &&
        (!att || !att.isPDFAttachment() || GENERATED.test(att.getField("title")))
    ) {
        att = item
            .getAttachments()
            .map((id) => Zotero.Items.get(id))
            .find(
                (a) =>
                    a.isPDFAttachment() && !GENERATED.test(a.getField("title")),
            );
    }
    if (!att || !att.isPDFAttachment())
        throw new Error("所选条目没有 PDF 附件。");
    if (GENERATED.test(att.getField("title")))
        throw new Error("请选择原始 PDF，避免重复翻译。");
    const file = await att.getFilePathAsync();
    if (!file) throw new Error("找不到本地 PDF，请先下载附件。");
    const options = {
        formats,
        ...getTranslationOptions(backend),
    };
    const info = backendInfo(backend);
    return processJob(options, file, update, async (path, form, result) => {
        const parent = att.parentItemID || undefined;
        const baseTitle = info.label + " · " + forms[form];
        await Zotero.Attachments.importFromFile({
            file: path,
            libraryID: att.libraryID,
            parentItemID: parent,
            collections: parent ? undefined : att.getCollections(),
            title:
                baseTitle +
                (form !== "preview" &&
                parent &&
                Zotero.Items.get(parent)
                    .getAttachments()
                    .some(
                        (id) =>
                            Zotero.Items.get(id).getField("title") === baseTitle,
                    )
                    ? "（" +
                      options.workers +
                      " 路 · " +
                      new Date().toLocaleString() +
                      "）"
                    : "") +
                (result.status === "partial" ? "（部分完成）" : ""),
            contentType: "application/pdf",
        });
    });
}

async function cancel() {
    if (!active) return;
    active.cancel = true;
    if (active.dir)
        await IOUtils.writeUTF8(join(active.dir, "cancel"), "1").catch(
            () => {},
        );
}

async function run(formats) {
    const win = Zotero.getMainWindow();
    const backend = getBackend();
    const info = backendInfo(backend);
    const notify = (s) =>
        Services.prompt.alert(win, APP_NAME + " · " + info.label, s);
    if (active) return notify("已有任务正在运行。可在工具菜单中取消。");
    const items = formats ? win.ZoteroPane.getSelectedItems() : [];
    if (formats && !items.length) return notify("请先选择论文或 PDF。");
    if (
        formats &&
        formats[0] !== "preview" &&
        !Services.prefs.getBoolPref(PREFIX + info.noticePref, false)
    ) {
        if (
            !Services.prompt.confirm(win, info.noticeTitle, info.noticeBody)
        )
            return;
        Services.prefs.setBoolPref(PREFIX + info.noticePref, true);
    }
    active = { cancel: false };
    let pw;
    const errors = [];
    try {
        pw = new Zotero.ProgressWindow({ window: win });
        pw.changeHeadline(APP_NAME + " · " + info.label);
        pw.show();
        const progress = new pw.ItemProgress("attachmentPDF", "准备本机组件…");
        if (!formats) {
            const result = await processJob(
                { check: true, backend },
                null,
                (s) => progress.setText(s),
            );
            progress.setText(result.message);
            progress.setProgress(100);
            return;
        }
        let done = 0;
        for (let i = 0; i < items.length && !active.cancel; i++) {
            const tag = i + 1 + "/" + items.length + "  ";
            try {
                const r = await translateItem(
                    items[i],
                    formats,
                    backend,
                    (msg) => progress.setText(tag + msg),
                );
                done++;
                if (r.status === "partial") {
                    const pages = new Set([
                        ...r.skipped,
                        ...r.untranslated.map((x) =>
                            Number(x.slice(1).split("-")[0]),
                        ),
                    ]);
                    errors.push(
                        tag +
                            "第 " +
                            [...pages].sort((a, b) => a - b).join("、") +
                            " 页部分内容保留原文。",
                    );
                }
                progress.setText(
                    tag +
                        (r.status === "preview"
                            ? "绿色正文 " +
                              r.total +
                              " 段，橙色行号 " +
                              r.numbers +
                              " 个"
                            : "已译 " +
                              r.translated +
                              "/" +
                              r.total +
                              " 段，识别 " +
                              r.numbers +
                              " 个行号"),
                );
            } catch (e) {
                errors.push(tag + e.message);
            }
            progress.setProgress(Math.floor((100 * (i + 1)) / items.length));
        }
        pw.changeHeadline(
            active.cancel
                ? "翻译已取消"
                : info.label + " 已处理 " + done + "/" + items.length + " 篇",
        );
    } catch (e) {
        errors.push(e.message);
    } finally {
        active = null;
        pw?.startCloseTimer(6500);
        if (errors.length) notify(errors.join("\n"));
    }
}

function action(label, callback) {
    return {
        menuType: "menuitem",
        onShowing: (_, ctx) => {
            ctx.menuElem.setAttribute(
                "label",
                typeof label === "function" ? label() : label,
            );
        },
        onCommand: callback,
    };
}

function getTranslationOptions(backend = getBackend()) {
    const p = Services.prefs;
    const info = backendInfo(backend);
    let model = p.getStringPref(PREFIX + info.modelPref, "");
    let effort = "";
    if (backend === "codex") {
        if (model.includes("@")) {
            const idx = model.indexOf("@");
            effort = model.slice(idx + 1);
            model = model.slice(0, idx);
        } else {
            effort = p.getStringPref(PREFIX + "codexEffort", "");
        }
    }
    const dualOrder = p.getStringPref(PREFIX + "dualOrder", "en-zh");
    return {
        backend,
        workers: p.getIntPref(PREFIX + "workers", 5),
        model,
        effort,
        scale: p.getIntPref(PREFIX + "scale", 100),
        font: p.getStringPref(PREFIX + "font", "default"),
        latinFont: p.getStringPref(PREFIX + "latinFont", "same"),
        mathFont: p.getStringPref(PREFIX + "mathFont", "original"),
        dualOrder: dualOrder === "zh-en" ? "zh-en" : "en-zh",
        keepNumbers: p.getBoolPref(PREFIX + "keepNumbers", false),
    };
}

async function panel(root) {
    const el = (name) => root.querySelector("#czt-" + name);
    const status = (msg) => (el("status").textContent = msg);
    const home = Services.dirsvc.get(
        "Home",
        Components.interfaces.nsIFile,
    ).path;
    const valid = (id, allowEffort = false) =>
        allowEffort
            ? /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}(?:@[a-z]{2,16})?$/.test(id)
            : /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$/.test(id);
    const modelLists = {
        codex: [],
        antigravity: DEFAULT_AGY_MODELS.slice(),
    };
    const codexDefaultEffort = {};

    const normalizeModels = (items, allowEffort = false) => {
        const out = [];
        const seen = new Set();
        for (const item of items || []) {
            const slug = item && typeof item.slug === "string" ? item.slug : "";
            if (!slug || !valid(slug, allowEffort) || seen.has(slug)) continue;
            seen.add(slug);
            out.push({
                slug,
                label:
                    typeof item.label === "string" && item.label.trim()
                        ? item.label.trim()
                        : slug,
            });
        }
        return out;
    };

    try {
        const cache = await IOUtils.readJSON(
            join(home, ".codex", "models_cache.json"),
        );
        const expanded = [];
        for (const m of cache.models || []) {
            if (!m || m.visibility !== "list" || !m.slug) continue;
            const baseLabel = (m.display_name || m.slug).trim();
            const levels = (m.supported_reasoning_levels || [])
                .map((lvl) => (typeof lvl === "string" ? lvl : lvl?.effort))
                .filter((e) => typeof e === "string" && /^[a-z]{2,16}$/.test(e));
            if (m.default_reasoning_level)
                codexDefaultEffort[m.slug] = m.default_reasoning_level;
            if (levels.length) {
                for (const ef of levels) {
                    const efLabel =
                        EFFORT_DISPLAY[ef] ||
                        ef[0].toUpperCase() + ef.slice(1);
                    expanded.push({
                        slug: m.slug + "@" + ef,
                        label: baseLabel + " (" + efLabel + ")",
                    });
                }
            } else {
                expanded.push({ slug: m.slug, label: baseLabel });
            }
        }
        modelLists.codex = normalizeModels(expanded, true);
    } catch (_) {
        /* Manual ID entry remains available without the Codex CLI cache. */
    }
    try {
        const cached = await IOUtils.readJSON(
            join(base(), "antigravity-models.json"),
        );
        const clean = normalizeModels(cached);
        if (clean.length) modelLists.antigravity = clean;
    } catch (_) {
        /* Fall back to built-in Antigravity model list until probe runs. */
    }

    const fontChecks = [
        [
            "font",
            {
                heiti: "/System/Library/Fonts/STHeiti Light.ttc",
                songti: "/System/Library/Fonts/Supplemental/Songti.ttc",
                wenkai: join(
                    home,
                    ".cache",
                    "babeldoc",
                    "fonts",
                    "LXGWWenKaiGB-Regular.1.520.ttf",
                ),
            },
        ],
        [
            "latinFont",
            {
                times: "/System/Library/Fonts/Supplemental/Times New Roman.ttf",
                georgia: "/System/Library/Fonts/Supplemental/Georgia.ttf",
                palatino: "/System/Library/Fonts/Palatino.ttc",
                charter: "/System/Library/Fonts/Supplemental/Charter.ttc",
                helvetica: "/System/Library/Fonts/HelveticaNeue.ttc",
                arial: "/System/Library/Fonts/Supplemental/Arial.ttf",
                avenir: "/System/Library/Fonts/Avenir Next.ttc",
                courier: "/System/Library/Fonts/Supplemental/Courier New.ttf",
            },
        ],
        [
            "mathFont",
            {
                stix: "/System/Library/Fonts/Supplemental/STIXTwoMath.otf",
                times: "/System/Library/Fonts/Supplemental/Times New Roman Italic.ttf",
                georgia: "/System/Library/Fonts/Supplemental/Georgia Italic.ttf",
                palatino: "/System/Library/Fonts/Palatino.ttc",
                charter: "/System/Library/Fonts/Supplemental/Charter.ttc",
            },
        ],
    ];
    for (const [selectId, paths] of fontChecks) {
        const selectEl = el(selectId);
        for (const [name, path] of Object.entries(paths)) {
            if (!(await IOUtils.exists(path))) {
                const item = selectEl.querySelector('[value="' + name + '"]');
                if (item) {
                    item.disabled = true;
                    item.textContent += "（未安装）";
                }
            }
        }
    }

    const modelControls = {
        codex: {
            select: el("codex-model"),
            extra: el("codex-extra"),
            input: el("codex-id"),
            pref: BACKENDS.codex.modelPref,
            defaultLabel: BACKENDS.codex.defaultModelLabel,
        },
        antigravity: {
            select: el("agy-model"),
            extra: el("agy-extra"),
            input: el("agy-id"),
            pref: BACKENDS.antigravity.modelPref,
            defaultLabel: BACKENDS.antigravity.defaultModelLabel,
        },
    };

    const populateModelSelect = (backend) => {
        const ctl = modelControls[backend];
        const doc = root.ownerDocument;
        const ns = "http://www.w3.org/1999/xhtml";
        let current = Services.prefs.getStringPref(PREFIX + ctl.pref, "");
        if (backend === "codex" && current && !current.includes("@")) {
            const legacyEffort =
                Services.prefs.getStringPref(PREFIX + "codexEffort", "") ||
                codexDefaultEffort[current] ||
                "";
            if (
                legacyEffort &&
                (modelLists.codex || []).some(
                    (m) => m.slug === current + "@" + legacyEffort,
                )
            ) {
                current = current + "@" + legacyEffort;
            }
        }
        ctl.select.replaceChildren();
        const defOpt = doc.createElementNS(ns, "option");
        defOpt.value = "";
        defOpt.textContent = ctl.defaultLabel;
        ctl.select.appendChild(defOpt);
        for (const { slug, label } of modelLists[backend] || []) {
            const option = doc.createElementNS(ns, "option");
            option.value = slug;
            option.textContent = label || slug;
            ctl.select.appendChild(option);
        }
        const customOpt = doc.createElementNS(ns, "option");
        customOpt.value = "custom";
        customOpt.textContent = "手动输入模型 ID…";
        ctl.select.appendChild(customOpt);
        ctl.select.value = current;
        if (ctl.select.selectedIndex < 0) ctl.select.value = "custom";
        ctl.extra.hidden = ctl.select.value !== "custom";
        ctl.input.value = current;
    };

    const setBadge = (prefix, state, text) => {
        const dot = el(prefix + "-dot");
        const label = el(prefix + "-state");
        if (!dot || !label) return;
        dot.className = "czt-dot" + (state ? " " + state : "");
        label.textContent = text;
    };

    const applyProbeData = (backends) => {
        if (!backends) return;
        const c = backends.codex;
        if (c) {
            setBadge("codex", c.ok ? "ok" : "err", c.summary || "未知状态");
            const list = normalizeModels(c.models, true);
            if (list.length) {
                modelLists.codex = list;
                populateModelSelect("codex");
            }
        }
        const a = backends.antigravity;
        if (a) {
            setBadge("agy", a.ok ? "ok" : "err", a.summary || "未知状态");
            const list = normalizeModels(a.models, false);
            if (list.length) {
                modelLists.antigravity = list;
                populateModelSelect("antigravity");
            }
        }
    };

    const read = () => {
        const backend = getBackend();
        const prefs = getTranslationOptions(backend);
        el("backend").value = backend;
        for (const name of [
            "workers",
            "scale",
            "font",
            "latinFont",
            "mathFont",
            "dualOrder",
        ])
            el(name).value = String(prefs[name]);
        el("keepNumbers").checked = prefs.keepNumbers;
        populateModelSelect("codex");
        populateModelSelect("antigravity");
    };
    read();

    try {
        const cachedStatus = await IOUtils.readJSON(
            join(base(), "cli-status.json"),
        );
        if (cachedStatus && cachedStatus.backends)
            applyProbeData(cachedStatus.backends);
    } catch (_) {
        /* Fresh probe will populate CLI status below. */
    }

    const refreshProbe = async (manual = false) => {
        const btn = el("probe");
        btn.disabled = true;
        if (manual) {
            setBadge("codex", "", "检测中…");
            setBadge("agy", "", "检测中…");
            status("正在检测 Codex 与 Antigravity CLI 连接状态…");
        }
        try {
            const payload = await probeBackends();
            if (!root.isConnected) return;
            applyProbeData(payload.backends);
            if (manual) status("CLI 连接状态与模型列表已更新。");
        } catch (e) {
            if (!root.isConnected) return;
            setBadge("codex", "err", "检测失败");
            setBadge("agy", "err", "检测失败");
            if (manual) status("检测失败：" + e.message);
        } finally {
            if (root.isConnected) btn.disabled = false;
        }
    };

    el("probe").addEventListener("click", () => refreshProbe(true));
    refreshProbe(false);

    const save = () => {
        const p = Services.prefs;
        const backend =
            el("backend").value in BACKENDS ? el("backend").value : "codex";
        p.setStringPref(PREFIX + "backend", backend);
        for (const key of ["workers", "scale"])
            p.setIntPref(PREFIX + key, Number(el(key).value));
        p.setStringPref(PREFIX + "font", el("font").value);
        p.setStringPref(PREFIX + "latinFont", el("latinFont").value);
        p.setStringPref(PREFIX + "mathFont", el("mathFont").value);
        p.setStringPref(PREFIX + "dualOrder", el("dualOrder").value);
        p.setBoolPref(PREFIX + "keepNumbers", el("keepNumbers").checked);

        let invalidMsg = "";
        for (const [key, ctl] of Object.entries(modelControls)) {
            const custom = ctl.select.value === "custom";
            ctl.extra.hidden = !custom;
            const id = custom ? ctl.input.value.trim() : ctl.select.value;
            if (custom && !valid(id, key === "codex")) {
                invalidMsg =
                    "请输入有效的 " +
                    BACKENDS[key].label +
                    " 模型 ID，当前仍使用原模型。";
                continue;
            }
            p.setStringPref(PREFIX + ctl.pref, id);
            if (key === "codex") p.clearUserPref(PREFIX + "codexEffort");
        }
        status(invalidMsg || "已保存，下次翻译生效。");
    };

    root.addEventListener("change", save);
    el("codex-id").addEventListener("input", save);
    el("agy-id").addEventListener("input", save);
    el("reset").addEventListener("click", () => {
        for (const key of [
            "backend",
            "model",
            "codexEffort",
            "antigravityModel",
            "workers",
            "scale",
            "font",
            "latinFont",
            "mathFont",
            "dualOrder",
            "keepNumbers",
        ])
            Services.prefs.clearUserPref(PREFIX + key);
        read();
        status("已恢复默认设置。");
    });
}

function startup({ id, rootURI }) {
    Zotero.pdf2zhCodexPanel = panel;
    Zotero.PreferencePanes.register({
        pluginID: id,
        label: APP_NAME,
        src: "panel.xhtml",
    }).catch((e) => Zotero.logError(e));
    pluginRoot = rootURI;
    const add = (menuID, target, menus) =>
        registrations.push(
            Zotero.MenuManager.registerMenu({
                menuID,
                pluginID: id,
                target,
                menus,
            }),
        );
    add("codex-text", "main/library/item", [
        {
            menuType: "submenu",
            onShowing: (_, ctx) =>
                ctx.menuElem.setAttribute(
                    "label",
                    APP_NAME + " · 翻译论文正文（" + backendInfo().label + "）",
                ),
            menus: [
                action("本机预览翻译范围（生成附件）", () => run(["preview"])),
                action("左右对照 PDF", () => run(["dual"])),
                action("中文单语 PDF", () => run(["mono"])),
                action("同时生成单语和对照版", () => run(["mono", "dual"])),
                action("原文与译文交替排列", () => run(["alternating"])),
                action("双栏裁剪对照", () => run(["columns"])),
            ],
        },
    ]);
    const keep = () =>
        Services.prefs.getBoolPref(PREFIX + "keepNumbers", false);
    add("codex-tools", "main/menubar/tools", [
        action(
            () => APP_NAME + " · 检查翻译环境（" + backendInfo().label + "）",
            () => run(null),
        ),
        action(
            () =>
                getBackend() === "antigravity"
                    ? APP_NAME + " · 引擎：Antigravity（点击切换 Codex）"
                    : APP_NAME + " · 引擎：Codex（点击切换 Antigravity）",
            () =>
                Services.prefs.setStringPref(
                    PREFIX + "backend",
                    getBackend() === "antigravity" ? "codex" : "antigravity",
                ),
        ),
        action(
            () =>
                keep()
                    ? APP_NAME + " · 译文行号已保留（点击隐藏）"
                    : APP_NAME + " · 译文行号已隐藏（点击保留）",
            () => Services.prefs.setBoolPref(PREFIX + "keepNumbers", !keep()),
        ),
        action(APP_NAME + " · 取消翻译", cancel),
    ]);
}
function shutdown(data, reason) {
    if (reason !== APP_SHUTDOWN) {
        delete Zotero.pdf2zhCodexPanel;
        for (const key of registrations)
            if (key) Zotero.MenuManager.unregisterMenu(key);
    }
    return cancel();
}
function onMainWindowLoad() {}
function onMainWindowUnload() {}
