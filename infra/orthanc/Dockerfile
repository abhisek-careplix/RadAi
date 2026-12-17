# Orthanc PACS + OHIF + DICOMweb with RadAI's new-study hook baked in (Cloud Run cannot bind-mount files).
FROM orthancteam/orthanc:latest
COPY radai.lua /scripts/radai.lua
# OHIF user configuration: the plugin defaults plus a "Back to RadAI" header link and no PACS study list.
# Enabled by ORTHANC__OHIF__USER_CONFIGURATION=/etc/orthanc/ohif-radai.js (deploy/gcp/deploy.sh).
COPY ohif-radai.js /etc/orthanc/ohif-radai.js
