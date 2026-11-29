// These examples run locally. The separate player demo collects live votes.
const examples = {
  paintings: {
    question: "Which poppy do you prefer?",
    choices: [
      ["test03-0.webp", "A rounded scarlet bloom on a straight stem"],
      ["test03-1.webp", "A curved red poppy with loosely painted petals"],
    ],
  },
  layouts: {
    question: "Which layout is easier to scan?",
    choices: [
      ["layout-cluttered.svg", "Page with several competing buttons and a popup"],
      ["layout-tidy.svg", "Page with one headline, one image and a single button"],
    ],
  },
  frames: {
    question: "Which edit looks more natural?",
    choices: [
      ["frame-clean.webp", "Engraved eye with an even outline"],
      ["frame-glitch.webp", "Engraved eye with a distorted pupil"],
    ],
  },
  levels: {
    question: "Which level would you play?",
    choices: [
      ["level-fair.svg", "A platform trail with coins and a flag"],
      ["level-gap.svg", "Platforms separated by a wide gap"],
    ],
  },
  tone: {
    question: "Which message feels more helpful?",
    choices: [
      [null, "Request processed. Do not reply."],
      [null, "Your refund is on its way. Let us know if you need anything else."],
    ],
  },
  meshes: {
    question: "Which mesh looks solid?",
    choices: [
      ["mesh-broken.svg", "A fragmented cube with spikes"],
      ["mesh-solid.svg", "A shaded cube with connected edges"],
    ],
  },
  agents: {
    question: "Which path would you trust?",
    choices: [
      ["agent-clean.svg", "A short path leading to a completed task"],
      ["agent-loop.svg", "A path returning to the same step"],
    ],
  },
  voices: {
    question: "Which waveform looks smoother?",
    choices: [
      ["voice-natural.svg", "A rounded waveform"],
      ["voice-robotic.svg", "A stepped waveform"],
    ],
  },
};

const picker = document.querySelector("#example");
const buttons = [...document.querySelectorAll("[data-choice]")];
const feedback = document.querySelector("#feedback");
const selections = new Map();

function showSelection() {
  const selected = selections.get(picker.value);
  for (const button of buttons) {
    button.setAttribute("aria-pressed", String(button.dataset.choice === selected));
  }
  feedback.textContent = selected
    ? `You picked ${selected}. This preview stays in your browser.`
    : "Pick A or B. This preview stays in your browser.";
}

function showExample() {
  const example = examples[picker.value];
  document.querySelector("#question").textContent = example.question;
  buttons.forEach((button, index) => {
    const [file, description] = example.choices[index];
    const option = document.createElement("span");
    option.textContent = button.dataset.choice;
    const content = document.createElement(file ? "img" : "span");
    if (file) {
      content.src = "assets/" + file;
      content.alt = description;
    } else {
      content.textContent = description;
      content.className = "reply";
    }
    button.replaceChildren(content, option);
    button.disabled = false;
  });
  showSelection();
}

for (const button of buttons) {
  button.addEventListener("click", () => {
    selections.set(picker.value, button.dataset.choice);
    showSelection();
  });
}
picker.addEventListener("change", showExample);
document.querySelector("#example-picker").hidden = false;
showExample();
