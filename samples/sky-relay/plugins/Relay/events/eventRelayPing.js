const id = "EVENT_RELAY_PING";
const name = "Relay ping";
const groups = ["EVENT_GROUP_MUSIC"];
const fields = [
  { key: "score", label: "Relays lit", type: "variable", defaultValue: "0" },
  { key: "pitch", label: "Tone (Hz)", type: "number", min: 100, max: 4000, defaultValue: 810 }
];

const compile = (input, helpers) => {
  const { variableInc, soundStartTone } = helpers;
  variableInc(input.score);
  const period = Math.round(2048 - 131072 / input.pitch);
  soundStartTone(period, 9, "high");
};

module.exports = { id, name, groups, fields, compile };
