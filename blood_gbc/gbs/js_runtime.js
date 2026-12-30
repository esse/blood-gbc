// One realm per event module. Only JSON and recorded helper calls cross the boundary.
(() => {
  "use strict";
  let handler, defaults, packet, failure;
  const parse = JSON.parse, stringify = JSON.stringify;
  const own = Object.hasOwn;
  const console = { log() {}, warn() {}, error() {}, info() {}, debug() {} };
  globalThis.console = console;

  function load({ files, entry }) {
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
    function requireFile(dir, path) {
      if (builtins.has(path)) return builtins.get(path);
      if (typeof path !== "string" || !path.startsWith("."))
        throw Error("unsupported JavaScript module " + path);
      const key = resolve(dir, path);
      const name = ["", ".js", ".json", ".mjs", ".cjs", "/index.js"].map(s => key + s)
        .find(k => own(files, k));
      if (!name) throw Error("missing JavaScript module " + key);
      if (cache.has(name)) return cache.get(name).exports;
      const module = { exports: {} };
      cache.set(name, module);
      const item = files[name];
      if (name.endsWith(".json")) {
        module.exports = parse(item.text);
      } else {
        if (!/\.[cm]?js$/.test(name)) throw Error("expected a JavaScript or JSON module");
        const folder = name.split("/").slice(0, -1).join("/");
        const require = p => requireFile(folder, p);
        const fn = new Function("module", "exports", "require", item.module ?? item.text);
        fn.call(module.exports, module, module.exports, require);
      }
      return module.exports;
    }
    const mod = requireFile("", "./" + entry);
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
