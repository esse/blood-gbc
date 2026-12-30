import { readJSON } from "plugin-api";

export const id = "EVENT_WIND_PROFILE";
export const name = "Set wind profile";
export const groups = ["EVENT_GROUP_SCENE"];
export const fields = [
  { key: "profile", type: "text", label: "Profile", defaultValue: "ridge" },
  { key: "strength", type: "number", label: "Strength", min: 0, max: 4, defaultValue: 2 },
];

class WindProfile {
  constructor(values) {
    if (!Array.isArray(values) || values.length !== 8 || !values.every(Number.isInteger))
      throw new Error("A wind profile must have eight integer samples");
    if (values.reduce((sum, step) => sum + step, 0) !== 0)
      throw new Error("A full wind cycle must return the plane to its starting height");
    this.values = values;
  }

  scale(strength) {
    return this.values.map(step => Math.max(-16, Math.min(16, step * strength)));
  }
}

export async function compile(input, helpers) {
  const profiles = await Promise.resolve(readJSON("profiles.json"));
  const wind = new WindProfile(profiles[input.profile]);
  const setWeather = () => helpers.nativeCall("set_weather", wind.scale(input.strength));
  setWeather();
  helpers.inputScriptSet(["select"], true, () => {
    helpers.dataSave(0, () => helpers.soundPlayBeep(2, 8, "high"), () => {
      setWeather();
      helpers.musicPlay("aerogram", true);
    });
  });
}
