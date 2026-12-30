// One realm per event module. Only JSON and recorded helper calls cross the boundary.
(() => {
  "use strict";
  let handler, defaults, packet, failure;
  const parse = JSON.parse, stringify = JSON.stringify;
  const own = Object.hasOwn;
  const console = { log() {}, warn() {}, error() {}, info() {}, debug() {} };
  globalThis.console = console;

  async function load({ files, entry }) {
    const cache = new Map();
    const l10n = (key) => key;
    l10n.default = l10n;
    const trimLines = (s) => String(s).split("\n").map(line => line.trim()).join("\n");
    trimLines.default = trimLines;
    function resolve(dir, path) {
      if (typeof path !== "string" || /^[\\/]|^[a-z]:/i.test(path) || path.includes("\0"))
        throw Error("invalid plugin file path");
      const parts = dir ? dir.split("/") : [];
      for (const part of path.replaceAll("\\", "/").split("/")) {
        if (part === "." || part === "") continue;
        if (part === "..") {
          if (!parts.length) throw Error("path leaves the events directory");
          parts.pop();
        } else parts.push(part);
      }
      return parts.join("/");
    }
    function readFile(file, encoding) {
      const key = resolve("", file);
      if (!own(files, key)) throw Error("missing plugin file " + key);
      const item = files[key];
      if (!encoding) return Uint8Array.fromBase64(item.bytes);
      if (!/^utf-?8$/i.test(encoding) || !own(item, "text"))
        throw Error("expected UTF-8 plugin data in " + key);
      return item.text;
    }
    const readText = path => readFile(path, "utf8");
    const api = { l10n, readFile, readText, readJSON: path => parse(readText(path)) };
    const builtins = new Map([
      ["plugin-api", api],
      ["shared/lib/scriptValue/types", {
        isConstScriptValue: v => (v?.type === "number" && typeof v.value === "number")
          || (v?.type === "constant" && typeof v.value === "string")
      }],
      ["../helpers/l10n", l10n],
      ["../helpers/trimlines", trimLines],
      ["shared/lib/helpers/trimlines", trimLines],
    ]);
    const AsyncFunction = (async function() {}).constructor;
    function namespace(record) {
      const value = record.module.exports;
      if (record.esm) return value;
      // Preserve the identity of CommonJS/JSON values and of their namespace
      // objects across repeated import() calls.
      if (!record.namespace) {
        const ns = Object.create(null);
        for (const key of Object.keys(value ?? {})) {
          Object.defineProperty(ns, key, { enumerable: true, get: () => value[key] });
        }
        if (!own(ns, "default")) ns.default = value;
        record.namespace = ns;
      }
      return record.namespace;
    }
    function requireFile(dir, path) {
      if (builtins.has(path)) {
        if (!cache.has(path)) cache.set(path, { module: { exports: builtins.get(path) } });
        return cache.get(path);
      }
      if (typeof path !== "string" || !path.startsWith("."))
        throw Error("unsupported JavaScript module " + path);
      const key = resolve(dir, path);
      const name = ["", ".js", ".json", ".mjs", ".cjs", "/index.js", "/index.mjs", "/index.cjs"]
        .map(s => key + s).find(k => own(files, k));
      if (!name) throw Error("missing JavaScript module " + key);
      if (cache.has(name)) return cache.get(name);
      const item = files[name];
      const folder = name.split("/").slice(0, -1).join("/");
      const module = { exports: {} };
      const record = { module, esm: item.esm };
      cache.set(name, record);

      function ready(path) {
        const dep = requireFile(folder, path);
        if (dep.pending) throw Error("use import() for asynchronous module " + path);
        return dep;
      }
      const require = p => ready(p).module.exports;
      require.namespace = p => namespace(ready(p));
      require.import = async p => {
        const dep = requireFile(folder, p);
        await dep.pending;
        return namespace(dep);
      };
      require.meta = Object.freeze({ url: "plugin://events/" + name.split("/").map(encodeURIComponent).join("/") });
      require.export = (key, get) => Object.defineProperty(module.exports, key, { get, enumerable: true });
      require.exportAll = ns => {
        for (const key of Object.keys(ns)) {
          if (key !== "default" && !own(module.exports, key)) require.export(key, () => ns[key]);
        }
      };
      function evaluate() {
        if (name.endsWith(".json")) {
          module.exports = parse(item.text);
          return;
        }
        if (!/\.[cm]?js$/.test(name)) throw Error("expected a JavaScript or JSON module");
        const Factory = item.async ? AsyncFunction : Function;
        const code = (item.esm ? '"use strict";\n' : "") + (item.module ?? item.text);
        const fn = new Factory("module", "exports", "require", code);
        const result = fn.call(item.esm ? undefined : module.exports, module, module.exports, require);
        if (item.async) return result;
      }
      // A synchronous CommonJS require must stay synchronous. Only pause the
      // loader for a module graph that actually contains top-level await.
      try {
        let pending;
        for (const path of item.dependencies || []) {
          const preload = () => requireFile(folder, path).pending;
          pending = pending ? pending.then(preload) : preload();
        }
        pending = pending ? pending.then(evaluate) : evaluate();
        if (pending) record.pending = pending.then(() => { record.pending = undefined; });
      } catch (error) {
        cache.delete(name);
        throw error;
      }
      return record;
    }
    const root = requireFile("", "./" + entry);
    await root.pending;
    const mod = root.module.exports;
    handler = mod.default ?? mod;
    if (typeof handler.id !== "string" || typeof handler.compile !== "function")
      throw Error("expected a JavaScript event with id and compile");
    defaults = Object.create(null);
    function fields(list, depth) {
      if (depth > 16) throw Error("event field nesting exceeds 16 levels");
      for (const field of list || []) {
        if (field.fields) fields(field.fields, depth + 1);
        if (field.key && own(field, "defaultValue")) defaults[field.key] = field.defaultValue;
        else if (field.key && field.type === "events") defaults[field.key] = [];
      }
    }
    fields(handler.fields, 0);
    return handler.id;
  }

  function compile({ args, children, context }) {
    const refs = new WeakMap(), methods = new Map();
    const calls = [];
    let output = calls, count = 0;
    function encode(value) {
      if (value === undefined) return ["undefined"];
      if (refs.has(value)) return ["ref", refs.get(value)];
      if (typeof value === "function") {
        const before = output;
        output = [];
        try {
          const ret = value();
          if (ret && typeof ret.then === "function")
            throw Error("branch callbacks must finish synchronously");
          return ["branch", output];
        } finally { output = before; }
      }
      // Snapshot mutable arguments when the helper is invoked.
      const copy = stringify(value, (k, v) => {
        if (typeof v === "number" && (!Number.isFinite(v) || Math.abs(v) > Number.MAX_SAFE_INTEGER))
          throw Error("invalid numeric helper argument");
        if (typeof v === "function" || typeof v === "symbol")
          throw Error("invalid nested helper argument");
        return v;
      });
      return ["value", parse(copy)];
    }
    function invoke(name, values) {
      if (++count > 4096) throw Error("JavaScript helper call limit exceeded");
      const id = count;
      output.push([id, name, values.map(encode)]);
      if (name === "getNextLabel" || name === "getProjectileIndex") {
        const ref = { [Symbol.toPrimitive]: () => id };
        refs.set(ref, id);
        return ref;
      }
      if (name === "_compileSubScript") return "blood_sub_" + id;
    }
    const helpers = new Proxy(context, {
      get(target, prop) {
        if (own(target, prop)) return target[prop];
        if (typeof prop !== "string" || prop === "then") return undefined;
        if (!methods.has(prop)) methods.set(prop, (...values) => invoke(prop, values));
        return methods.get(prop);
      }
    });
    const input = { ...parse(stringify(defaults)), ...args, ...children };
    return Promise.resolve(handler.compile(input, helpers)).then(() => calls);
  }

  return function(message) {
    if (!message) {
      if (failure !== undefined) throw Error(failure);
      if (packet === undefined) throw Error("JavaScript promise did not settle");
      return packet;
    }
    failure = packet = undefined;
    const request = parse(message);
    const value = request.action === "load" ? load(request) : compile(request);
    Promise.resolve(value).then(data => { packet = stringify(data); })
      .catch(error => { failure = String(error); });
  };
})()
