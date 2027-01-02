// The editor owns this job until it reports a terminal state. Only the CLI's
// session watchdog may time it out. Never resubmit a job or infer success.
function routingJob(job) {
    if (typeof job?.jobId !== "string" || !job.jobId.trim())
        throw new Error('Native router status uncertain');
    return job.jobId;
}

async function waitForRouting(api, jobId, onProgress) {
    let stopped;
    for (;;) {
        await new Promise(resolve => setTimeout(resolve, 500));
        let status;
        try {
            status = await api.getAutoJobStatus(jobId);
        } catch {
            throw new Error('Native router status uncertain');
        }
        if (!status || (status.jobId !== undefined && status.jobId !== jobId))
            throw new Error('Native router status uncertain');
        if (['completed','failed','canceled','cancelled'].includes(status.state)) {
            if (stopped) throw stopped;
            return status;
        }
        if (!['queued','running'].includes(status.state))
            throw new Error('Native router status uncertain');
        if (onProgress && !stopped) {
            try {
                await onProgress(status);
            } catch (error) {
                // Stop or a lost controller. Cancellation races completion, so
                // the return value alone cannot authorize a save or handoff.
                stopped = error;
                try { await api.cancelAutoJob(jobId); } catch { /* verify via status */ }
            }
        }
    }
}

// The visible writer has already waited through the native mutation before
// comparing its canvas. Consume that receipt instead of polling a second time.
async function routingResult(api, job) {
    const id = routingJob(job);
    return job.aleceRoute ?? waitForRouting(api,id);
}
