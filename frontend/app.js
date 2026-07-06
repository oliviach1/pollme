// Application State
let quizData = null;
let currentQuestionIdx = 0;
let userAnswers = []; // Stores { issue: string, answer_text: string, answer_idx: number }
let sessionId = "";
let selectedElectionId = null;
let electionsList = [];

function escapeHtml(value) {
    return String(value || "").replace(/[&<>"']/g, char => ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        "\"": "&quot;",
        "'": "&#039;"
    }[char]));
}

function extractUrl(text) {
    const match = String(text || "").match(/https?:\/\/[^\s)]+/);
    return match ? match[0] : null;
}

const MONTH_NUMBER = {
    january: 0,
    february: 1,
    march: 2,
    april: 3,
    may: 4,
    june: 5,
    july: 6,
    august: 7,
    september: 8,
    october: 9,
    november: 10,
    december: 11
};

function getElectionDateScore(election) {
    const searchText = `${election.name || ""} ${election.description || ""}`;
    const exactDateMatch = searchText.match(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),\s*(\d{4})\b/i);

    if (exactDateMatch) {
        const month = MONTH_NUMBER[exactDateMatch[1].toLowerCase()];
        const day = Number(exactDateMatch[2]);
        const year = Number(exactDateMatch[3]);
        return Date.UTC(year, month, day);
    }

    const years = [...searchText.matchAll(/\b(20\d{2}|19\d{2})\b/g)].map(match => Number(match[1]));
    if (years.length > 0) {
        return Date.UTC(Math.max(...years), 11, 31);
    }

    return Number.NEGATIVE_INFINITY;
}

function sortElectionsByRecency(elections) {
    return [...elections].sort((left, right) => {
        const dateDifference = getElectionDateScore(right) - getElectionDateScore(left);
        return dateDifference || String(left.name || "").localeCompare(String(right.name || ""));
    });
}

const ISSUE_LEARNING_LINKS = {
    climate_and_energy: {
        label: "Read about climate and energy policy",
        url: "https://en.wikipedia.org/wiki/Climate_change_policy"
    },
    healthcare: {
        label: "Read about healthcare policy",
        url: "https://en.wikipedia.org/wiki/Health_policy"
    },
    education: {
        label: "Read about education policy",
        url: "https://en.wikipedia.org/wiki/Education_policy"
    },
    economy_and_taxes: {
        label: "Read about economic and tax policy",
        url: "https://en.wikipedia.org/wiki/Fiscal_policy"
    },
    foreign_policy: {
        label: "Read about foreign policy",
        url: "https://en.wikipedia.org/wiki/Foreign_policy"
    }
};

function buildQuestionLearningLink(question) {
    if (question.learning_url) {
        return {
            label: question.learning_label || "Read up before answering",
            url: question.learning_url
        };
    }

    if (ISSUE_LEARNING_LINKS[question.issue]) {
        return ISSUE_LEARNING_LINKS[question.issue];
    }

    const topic = question.issue_label || question.issue || question.question_text || "public policy";
    return {
        label: "Read up before answering",
        url: `https://en.wikipedia.org/wiki/Special:Search?search=${encodeURIComponent(topic)}`
    };
}

function renderCandidateTopics(topics) {
    if (!topics || topics.length === 0) {
        return "";
    }

    const matchedTopics = topics.filter(topic => topic.matched);
    const differentTopics = topics.filter(topic => !topic.matched);

    const renderTopicRows = (sectionTopics, emptyText) => {
        if (sectionTopics.length === 0) {
            return `<li class="topic-empty">${emptyText}</li>`;
        }

        return sectionTopics.map(topic => `
            <li class="topic-row">
                <div class="topic-name">${escapeHtml(topic.issue_label || topic.issue)}</div>
                <p>${escapeHtml(topic.candidate_position || "No detailed stance was available for this topic.")}</p>
            </li>
        `).join("");
    };

    return `
        <div class="candidate-topics">
            <div class="topic-section topic-section-matched">
                <div class="topic-section-header">
                    <i class="fa-solid fa-circle-check"></i>
                    <span>Matched policy choices</span>
                    <strong>${matchedTopics.length}</strong>
                </div>
                <ul>${renderTopicRows(matchedTopics, "No topics matched this candidate.")}</ul>
            </div>
            <div class="topic-section topic-section-different">
                <div class="topic-section-header">
                    <i class="fa-solid fa-circle-minus"></i>
                    <span>Different stances</span>
                    <strong>${differentTopics.length}</strong>
                </div>
                <ul>${renderTopicRows(differentTopics, "No differing stances for this candidate.")}</ul>
            </div>
        </div>
    `;
}

function buildTopicBreakdownFromQuiz(results) {
    if (results.topic_breakdown && Object.keys(results.topic_breakdown).length > 0) {
        return results.topic_breakdown;
    }

    if (!quizData || !quizData.questions || !userAnswers.length || !results.alignment) {
        return {};
    }

    const candidateNames = Object.keys(results.alignment);
    const fallbackBreakdown = {};
    candidateNames.forEach(name => {
        fallbackBreakdown[name] = [];
    });

    quizData.questions.forEach((question, questionIdx) => {
        const answer = userAnswers[questionIdx];
        const issueLabel = question.issue_label || question.issue.replace(/_/g, " ");
        candidateNames.forEach((candidateName, candidateIdx) => {
            const optionLetter = Object.keys(question.options || {})[candidateIdx];
            fallbackBreakdown[candidateName].push({
                issue: question.issue,
                issue_label: issueLabel,
                matched: Boolean(answer && answer.answer_idx === candidateIdx),
                candidate_position: optionLetter ? question.options[optionLetter] : "",
                user_choice: answer ? answer.answer_text : "",
                citations: []
            });
        });
    });

    return fallbackBreakdown;
}

function buildCitationsWithCandidatePages(results) {
    const citations = Array.isArray(results.citations) ? [...results.citations] : [];
    const candidateDetails = results.candidate_details || {};

    Object.keys(candidateDetails).forEach(candidateName => {
        const sourceUrl = candidateDetails[candidateName] && candidateDetails[candidateName].source_url;
        if (sourceUrl) {
            citations.unshift(`${candidateName} candidate page: ${sourceUrl}`);
        }
    });

    return [...new Set(citations)];
}

// DOM Elements
const welcomeSection = document.getElementById("welcome-section");
const quizSection = document.getElementById("quiz-section");
const resultsSection = document.getElementById("results-section");

const startBtn = document.getElementById("start-btn");
const prevBtn = document.getElementById("prev-btn");
const nextBtn = document.getElementById("next-btn");
const quizHomeBtn = document.getElementById("quiz-home-btn");
const restartBtn = document.getElementById("restart-btn");
const homeBtn = document.getElementById("home-btn");

const electionSearchInput = document.getElementById("election-search");
const searchBtn = document.getElementById("search-btn");
const electionsListContainer = document.getElementById("elections-list");

const questionText = document.getElementById("question-text");
const questionHelp = document.getElementById("question-help");
const optionsContainer = document.getElementById("options-container");
const issueBadge = document.getElementById("issue-badge");
const progressText = document.getElementById("progress-text");
const progressBarFill = document.getElementById("progress-bar-fill");

const candidatesContainer = document.getElementById("candidates-container");
const explanationText = document.getElementById("explanation-text");
const citationsList = document.getElementById("citations-list");
const secInjection = document.getElementById("sec-injection");
const secCitation = document.getElementById("sec-citation");

const loadingOverlay = document.getElementById("loading-overlay");
const loaderTitle = document.getElementById("loader-title");
const loaderSubtitle = document.getElementById("loader-subtitle");

const checkResearch = document.getElementById("check-research");
const checkGenerate = document.getElementById("check-generate");
const checkReview = document.getElementById("check-review");

// Initialize application
document.addEventListener("DOMContentLoaded", () => {
    generateSessionId();
    setupEventListeners();
    // Fetch initial list of elections
    fetchElections("");
});

// Generate a random secure session ID
function generateSessionId() {
    const chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789";
    let token = "session_";
    for (let i = 0; i < 16; i++) {
        token += chars.charAt(Math.floor(Math.random() * chars.length));
    }
    sessionId = token;
}

function setupEventListeners() {
    startBtn.addEventListener("click", startQuizFlow);
    prevBtn.addEventListener("click", showPreviousQuestion);
    nextBtn.addEventListener("click", handleNextOrSubmit);
    quizHomeBtn.addEventListener("click", returnHome);
    restartBtn.addEventListener("click", retakeSameQuiz);
    homeBtn.addEventListener("click", returnHome);
    
    // Search bar event listeners
    searchBtn.addEventListener("click", () => {
        fetchElections(electionSearchInput.value);
    });
    
    let debounceTimer;
    electionSearchInput.addEventListener("input", () => {
        clearTimeout(debounceTimer);
        const val = electionSearchInput.value.trim();
        if (val.length === 0) {
            fetchElections("");
        } else if (val.length >= 3) {
            debounceTimer = setTimeout(() => {
                fetchElections(val);
            }, 500);
        }
    });
    
    electionSearchInput.addEventListener("keypress", (e) => {
        if (e.key === "Enter") {
            fetchElections(electionSearchInput.value);
        }
    });
}

// Fetch elections from FastAPI
async function fetchElections(query) {
    try {
        if (query.trim()) {
            electionsListContainer.innerHTML = `<div class="loading-search"><i class="fa-solid fa-circle-notch fa-spin"></i> Finding elections that match your search...</div>`;
        } else {
            electionsListContainer.innerHTML = `<div class="loading-search"><i class="fa-solid fa-circle-notch fa-spin"></i> Loading featured elections...</div>`;
        }
        
        let url = "/api/elections";
        if (query.trim()) {
            url += `?query=${encodeURIComponent(query.trim())}`;
        }
        
        const response = await fetch(url);
        if (!response.ok) {
            throw new Error("Failed to search elections");
        }
        
        electionsList = sortElectionsByRecency(await response.json());
        renderElectionsList();
    } catch (error) {
        console.error("Error fetching elections:", error);
        electionsListContainer.innerHTML = `<div class="error-msg">Failed to load elections. Verify the server is running.</div>`;
    }
}

// Render election cards
function renderElectionsList() {
    electionsListContainer.innerHTML = "";
    const query = electionSearchInput.value.trim();
    
    // If no database matches, ask for a more specific real election query.
    if (electionsList.length === 0) {
        electionsListContainer.innerHTML = query.length >= 3
            ? `<div class="no-results-msg">No election matched that search. Try a more specific phrase like "2024 London mayoral election" or "2022 Pennsylvania Senate election".</div>`
            : `<div class="no-results-msg">Type at least 3 letters to search by state, country, year, or office.</div>`;
        selectedElectionId = null;
        startBtn.disabled = true;
        return;
    }
    
    electionsList.forEach(election => {
        const card = document.createElement("div");
        card.className = `election-item-card ${selectedElectionId === election.id ? 'selected' : ''}`;
        
        const isDynamic = election.id.startsWith("dynamic_search:") || election.id.startsWith("external_search:");
        const badgeHtml = isDynamic ? `<span class="badge-live-search"><i class="fa-solid fa-earth-americas"></i> Live Search</span> ` : "";
        
        const sourceLink = election.source_url
            ? `<a class="election-source-link" href="${escapeHtml(election.source_url)}" target="_blank" rel="noopener noreferrer"><i class="fa-solid fa-arrow-up-right-from-square"></i> Source</a>`
            : "";

        card.innerHTML = `
            <h5>${badgeHtml}${escapeHtml(election.name)}</h5>
            <p>${escapeHtml(election.description)}</p>
            ${sourceLink}
        `;
        
        card.addEventListener("click", () => {
            selectedElectionId = election.id;
            
            // Toggle selected class on list
            const cards = electionsListContainer.querySelectorAll(".election-item-card");
            cards.forEach(c => c.classList.remove("selected"));
            card.classList.add("selected");
            
            // Enable start button
            startBtn.disabled = false;
        });
        
        electionsListContainer.appendChild(card);
    });
}

// State 1 -> State 2: Call start quiz for selected election
async function startQuizFlow() {
    if (!selectedElectionId) return;
    
    const isDynamic = selectedElectionId.startsWith("dynamic_search:") || selectedElectionId.startsWith("external_search:");
    const loaderTitleText = isDynamic ? "Researching this election..." : "Preparing your quiz...";
    const loaderSubtitleText = isDynamic ? "Reading the selected election page and finding candidate information." : "Gathering policy information and writing balanced questions.";
    
    showLoader(loaderTitleText, loaderSubtitleText);
    resetChecklist();
    
    // For dynamic search, update checklists to reflect web queries
    if (isDynamic) {
        checkResearch.querySelector(".check-label").textContent = "Reading election details";
        checkGenerate.querySelector(".check-label").textContent = "Building candidate answer choices";
    } else {
        checkResearch.querySelector(".check-label").textContent = "Finding candidate policy information";
        checkGenerate.querySelector(".check-label").textContent = "Creating neutral answer choices";
    }
    
    setChecklistState(checkResearch, "active");
    
    // Simulate progression for UI response
    const researchTimer = setTimeout(() => {
        setChecklistState(checkResearch, "done");
        setChecklistState(checkGenerate, "active");
    }, 4000); // Give it slightly longer for web search latency

    const generateTimer = setTimeout(() => {
        setChecklistState(checkGenerate, "done");
        setChecklistState(checkReview, "active");
    }, 8000);

    try {
        const response = await fetch("/api/start-quiz", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ election_id: selectedElectionId })
        });

        if (!response.ok) {
            const errorMsg = await response.json().catch(() => ({}));
            throw new Error(errorMsg.detail || `Server returned code ${response.status}`);
        }

        quizData = await response.json();
        
        // Ensure checklist finishes nicely
        clearTimeout(researchTimer);
        clearTimeout(generateTimer);
        setChecklistState(checkResearch, "done");
        setChecklistState(checkGenerate, "done");
        setChecklistState(checkReview, "done");
        
        // Short pause to show completion
        setTimeout(() => {
            hideLoader();
            currentQuestionIdx = 0;
            userAnswers = new Array(quizData.questions.length).fill(null);
            renderQuestion();
            welcomeSection.classList.remove("active");
            quizSection.classList.add("active");
        }, 800);

    } catch (error) {
        clearTimeout(researchTimer);
        clearTimeout(generateTimer);
        hideLoader();
        console.error("Failed to generate quiz:", error);
        alert(`Could not build policy quiz: ${error.message}`);
    }
}

// Render the active question
function renderQuestion() {
    const question = quizData.questions[currentQuestionIdx];
    
    // Set text
    questionText.textContent = question.question_text;
    const learningLink = buildQuestionLearningLink(question);
    questionHelp.innerHTML = `
        <a href="${escapeHtml(learningLink.url)}" target="_blank" rel="noopener noreferrer">
            <i class="fa-solid fa-circle-info"></i>
            <span>${escapeHtml(learningLink.label)}</span>
            <i class="fa-solid fa-arrow-up-right-from-square"></i>
        </a>
    `;
    
    // Format issue tag
    const issueMap = {
        "climate_and_energy": "Climate & Energy",
        "healthcare": "Healthcare System",
        "education": "Education & Student Debt",
        "economy_and_taxes": "Economy & Taxes",
        "foreign_policy": "Foreign Policy & Defense"
    };
    issueBadge.textContent = question.issue_label || issueMap[question.issue] || question.issue.replace("_", " ");
    
    // Progress
    const totalQ = quizData.questions.length;
    progressText.textContent = `Question ${currentQuestionIdx + 1} of ${totalQ}`;
    progressBarFill.style.width = `${((currentQuestionIdx + 1) / totalQ) * 100}%`;
    
    // Clean option container
    optionsContainer.innerHTML = "";
    
    // Create options list
    const options = question.options; // Object: { A: str, B: str, C: str }
    const savedAnswer = userAnswers[currentQuestionIdx];
    
    Object.keys(options).forEach((key, idx) => {
        const optionItem = document.createElement("div");
        optionItem.className = `option-item ${savedAnswer && savedAnswer.answer_idx === idx ? 'selected' : ''}`;
        
        optionItem.innerHTML = `
            <div class="option-marker">${key}</div>
            <div class="option-text">${options[key]}</div>
        `;
        
        optionItem.addEventListener("click", () => selectOption(idx, options[key], question.issue));
        optionsContainer.appendChild(optionItem);
    });
    
    // Footer button state
    prevBtn.disabled = currentQuestionIdx === 0;
    
    if (savedAnswer) {
        nextBtn.disabled = false;
    } else {
        nextBtn.disabled = true;
    }
    
    if (currentQuestionIdx === totalQ - 1) {
        nextBtn.innerHTML = `<span>Submit Quiz</span> <i class="fa-solid fa-check"></i>`;
    } else {
        nextBtn.innerHTML = `<span>Next</span> <i class="fa-solid fa-arrow-right"></i>`;
    }
}

// Save choice
function selectOption(idx, text, issue) {
    userAnswers[currentQuestionIdx] = {
        issue: issue,
        answer_text: text,
        answer_idx: idx
    };
    
    // Update active class immediately
    const optionItems = optionsContainer.querySelectorAll(".option-item");
    optionItems.forEach((item, index) => {
        if (index === idx) {
            item.classList.add("selected");
        } else {
            item.classList.remove("selected");
        }
    });
    
    nextBtn.disabled = false;
}

function showPreviousQuestion() {
    if (currentQuestionIdx > 0) {
        currentQuestionIdx--;
        renderQuestion();
    }
}

function handleNextOrSubmit() {
    const totalQ = quizData.questions.length;
    
    if (currentQuestionIdx < totalQ - 1) {
        currentQuestionIdx++;
        renderQuestion();
    } else {
        submitQuizAnswers();
    }
}

// State 2 -> State 3: Submit Answers to API
async function submitQuizAnswers() {
    const isDynamic = selectedElectionId.startsWith("dynamic_search:") || selectedElectionId.startsWith("external_search:");
    const loaderTitleText = isDynamic ? "Comparing your answers..." : "Calculating your results...";
    const loaderSubtitleText = isDynamic ? "Matching your selections against candidates from the selected election page." : "Comparing your choices with candidate policy positions.";
    
    showLoader(loaderTitleText, loaderSubtitleText);
    
    // Customize checklist for results generation phase
    resetChecklist();
    if (isDynamic) {
        checkResearch.querySelector(".check-label").textContent = "Reviewing election candidates";
        checkGenerate.querySelector(".check-label").textContent = "Comparing matches and differences";
        checkReview.querySelector(".check-label").textContent = "Checking source links";
    } else {
        checkResearch.querySelector(".check-label").textContent = "Reviewing candidate policy information";
        checkGenerate.querySelector(".check-label").textContent = "Comparing matches and differences";
        checkReview.querySelector(".check-label").textContent = "Checking sources and safeguards";
    }
    
    setChecklistState(checkResearch, "active");
    
    const stage1Timer = setTimeout(() => {
        setChecklistState(checkResearch, "done");
        setChecklistState(checkGenerate, "active");
    }, 1500);

    const stage2Timer = setTimeout(() => {
        setChecklistState(checkGenerate, "done");
        setChecklistState(checkReview, "active");
    }, 3500);

    try {
        const payload = {
            session_id: sessionId,
            election_id: selectedElectionId,
            answers: userAnswers
        };

        const response = await fetch("/api/submit-quiz", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });

        if (!response.ok) {
            const errorMsg = await response.json();
            throw new Error(errorMsg.detail || "Server error");
        }

        const results = await response.json();
        
        clearTimeout(stage1Timer);
        clearTimeout(stage2Timer);
        setChecklistState(checkResearch, "done");
        setChecklistState(checkGenerate, "done");
        setChecklistState(checkReview, "done");

        setTimeout(() => {
            hideLoader();
            renderResults(results);
            quizSection.classList.remove("active");
            resultsSection.classList.add("active");
        }, 800);

    } catch (error) {
        clearTimeout(stage1Timer);
        clearTimeout(stage2Timer);
        hideLoader();
        console.error("Submission failed:", error);
        alert(`Failed to evaluate quiz results: ${error.message}`);
    }
}

// Render match metrics
function renderResults(results) {
    // 1. Render Candidate Matching Cards
    candidatesContainer.innerHTML = "";
    
    // Sort candidates by score descending
    const alignments = results.alignment; // { candidateName: float }
    const candidateData = results.candidate_details || {};
    const topicBreakdown = buildTopicBreakdownFromQuiz(results);

    const sortedCandidates = Object.keys(alignments).sort((a, b) => alignments[b] - alignments[a]);
    
    sortedCandidates.forEach((candidate, idx) => {
        const score = alignments[candidate];
        const info = candidateData[candidate] || { 
            party: "Discovered Candidate", 
            description: "This candidate's policy positions were gathered from available web sources for this quiz." 
        };
        const sourceLink = info.source_url
            ? `<a class="candidate-source-link" href="${escapeHtml(info.source_url)}" target="_blank" rel="noopener noreferrer"><i class="fa-solid fa-arrow-up-right-from-square"></i> Source</a>`
            : "";
        const card = document.createElement("div");
        card.className = `candidate-card ${idx === 0 ? 'first' : ''}`;
        
        card.innerHTML = `
            <h4>${escapeHtml(candidate)}</h4>
            <div class="candidate-party">${escapeHtml(info.party)}</div>
            <div class="percentage-ring">${score.toFixed(0)}%</div>
            <div class="match-bar-bg">
                <div class="match-bar-fill" style="width: 0%;"></div>
            </div>
            <div class="candidate-desc">${escapeHtml(info.description || info.desc)}</div>
            ${renderCandidateTopics(topicBreakdown[candidate])}
            ${sourceLink}
        `;
        
        candidatesContainer.appendChild(card);
        
        // Trigger width transition after render
        setTimeout(() => {
            const fill = card.querySelector(".match-bar-fill");
            if (fill) fill.style.width = `${score}%`;
        }, 100);
    });

    // 2. Render Text Explanation
    explanationText.innerHTML = escapeHtml(results.explanation).replace(/\n/g, "<br>");

    // 3. Render Citations List
    citationsList.innerHTML = "";
    const citations = buildCitationsWithCandidatePages(results);
    if (citations.length > 0) {
        citations.forEach(citation => {
            const li = document.createElement("li");
            const url = extractUrl(citation);
            if (url) {
                const link = document.createElement("a");
                link.href = url;
                link.target = "_blank";
                link.rel = "noopener noreferrer";
                link.textContent = citation;
                li.appendChild(link);
            } else {
                li.textContent = citation;
            }
            citationsList.appendChild(li);
        });
    } else {
        citationsList.innerHTML = "<li>No sources were returned for this result.</li>";
    }

    // 4. Update Security Checks
    const audit = results.security_audit;
    if (audit) {
        secInjection.textContent = `Active (${audit.prompt_injection_check})`;
        secInjection.className = "security-value success";
        
        const citVerification = audit.citation_verification;
        if (citVerification) {
            const percent = Math.round(citVerification.coverage_score * 100);
            secCitation.textContent = `${percent}% Match (${citVerification.passed ? 'Verified' : 'Review Required'})`;
            secCitation.className = `security-value ${citVerification.passed ? 'success' : 'warning'}`;
        }
    }
}

// Results actions
function retakeSameQuiz() {
    if (!quizData || !quizData.questions || quizData.questions.length === 0) {
        returnHome();
        return;
    }

    generateSessionId();
    currentQuestionIdx = 0;
    userAnswers = new Array(quizData.questions.length).fill(null);
    resultsSection.classList.remove("active");
    quizSection.classList.add("active");
    renderQuestion();
}

function returnHome() {
    generateSessionId();
    quizData = null;
    currentQuestionIdx = 0;
    userAnswers = [];
    selectedElectionId = null;
    electionSearchInput.value = "";
    fetchElections("");
    quizSection.classList.remove("active");
    resultsSection.classList.remove("active");
    welcomeSection.classList.add("active");
    startBtn.disabled = true;
}

// Loader Utilities
function showLoader(title, subtitle) {
    loaderTitle.textContent = title;
    loaderSubtitle.textContent = subtitle;
    loadingOverlay.classList.add("active");
}

function hideLoader() {
    loadingOverlay.classList.remove("active");
}

// Checklist Helpers
function resetChecklist() {
    [checkResearch, checkGenerate, checkReview].forEach(item => {
        item.className = "check-item";
    });
}

function setChecklistState(item, state) {
    if (state === "active") {
        item.classList.add("active");
    } else if (state === "done") {
        item.classList.remove("active");
        item.classList.add("done");
    }
}
