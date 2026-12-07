-- Tell the RadAI API whenever a study finishes arriving in Orthanc (C-STORE from a modality,
-- DICOMweb STOW-RS, or an upload). The API registers the study and queues AI analysis.
-- On Cloud Run the API is private: set RADAI_WEBHOOK_AUDIENCE and the hook adds a Google ID token
-- from the metadata server (sent as X-Serverless-Authorization).
local url = os.getenv("RADAI_WEBHOOK_URL") or "http://host.docker.internal:8000/api/orthanc/stable-study"
local token = os.getenv("RADAI_WEBHOOK_TOKEN") or ""
local audience = os.getenv("RADAI_WEBHOOK_AUDIENCE") or ""

local function idToken()
  if audience == "" then return nil end
  return HttpGet("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience=" .. audience,
                 { ["Metadata-Flavor"] = "Google" })
end

function OnStableStudy(studyId, tags, metadata)
  local ok, err = pcall(function()
    local headers = { ["Content-Type"] = "application/json", ["X-RadAI-Token"] = token }
    local id = idToken()
    if id then headers["X-Serverless-Authorization"] = "Bearer " .. id end
    HttpPost(url, '{"study":"' .. studyId .. '"}', headers)
  end)
  if not ok then
    print("RadAI webhook failed for study " .. studyId .. ": " .. tostring(err))
  end
end
