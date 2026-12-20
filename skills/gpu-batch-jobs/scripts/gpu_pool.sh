#!/bin/bash
# What GPUs the HTCondor pool offers right now: slot count, model, compute capability, memory (MB).
timeout 60 condor_status -constraint 'TotalGPUs > 0' -af GPUs_DeviceName GPUs_Capability GPUs_GlobalMemoryMb \
  | sort | uniq -c | sort -rn
