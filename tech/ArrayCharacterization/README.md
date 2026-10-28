# MemSysExplorer: Memory Array Characterization

Memory array characterization in MemSysExplorer is performed using an extended version of the [NVSim](https://github.com/SEAL-UCSB/NVSim) framework for broader embedded memory Design Space Exploration (DSE). It incorporates features and models from [NVSim](https://github.com/SEAL-UCSB/NVSim), [NVMExplorer](https://github.com/lpentecost/NVMExplorer), [DESTINY](https://code.ornl.gov/3d_cache_modeling_tool/destiny), and [NeuroSim](https://github.com/neurosim/DNN_NeuroSim_V1.4), and has been extended (2025) to include emerging transistor technologies and additional embedded DRAM (eDRAM) memory cell architectures (for example, 3 Transistor (3T) eDRAMs with mixed-threshold voltages).


## Features & Extensions

- **Supported Memory Types**
    - **SRAM**: Static random access memory
    - **1T1C eDRAM**: Standard capacitor-based dynamic random access memory
    - **3T eDRAM**: Three transistor eDRAM with per-cell support for mixed device types and threshold voltages (Vt)
    - [**333-eDRAM**](https://ieeexplore.ieee.org/document/11132950): 3T eDRAM leveraging monolithic 3D integration of 3 types of transistors including emerging transistor channel materials
    - **NVMs**: Support for various NVM technologies, including:
        + **CTT (Charge Trap Transistor)**
        + **FeFET (Ferroelectric Field-Effect Transistor)**: A type of NVM that uses a ferroelectric material to store data.
        + **MLC-CTT (Multi-Level Cell Charge Trap Transistor)**
        + **PCRAM (Phase Change Random Access Memory)**: A type of NVM that uses a phase-change material to store data.
        + **RRAM (Resistive Random Access Memory)**: A type of NVM that uses a resistive material to store data.
        + **SSTRAM (Spin-Transfer Torque Random Access Memory)**: A type of NVM that uses spin-transfer torque to store data.

- **Device Engineering Flexibility for Mixed-VT eDRAM**
    - Assign different transistor types (HP/LP) and process nodes for:
        - Peripherals (e.g., sense amps/decoders)
        - Write path (e.g., low-leakage/alternative node)
        - Read path (e.g., high-speed/alternative node)
    - For example:
        - High performance transistors for peripherals
        - Low leakage transistors for write path
        - High performance transistors for read path
- **Advanced Technology Nodes**
    - Includes advanced finFET nodes and experimental beyond-silicon technologies. Technology models ported and updated from NVSim and NeuroSim. For emerging devices (e.g., IGZO, CNFET), models are calibrated from academic sources:
        - Nodes above 22 nm are calibrated to the Predictive Technology Model ([PTM](https://mec.umn.edu/ptm)) Project as in [Neurosim](https://github.com/neurosim/DNN_NeuroSim_V1.4)
        - The 10 nm node is calibrated to IRDS 2016 as in [Neurosim](https://github.com/neurosim/DNN_NeuroSim_V1.4)
        - Silicon Technology nodes below 10 nm are calibrated to IRDS 2021 as in [Neurosim](https://github.com/neurosim/DNN_NeuroSim_V1.4)
        - Examples of beyond silicon transistor technologies for eDRAM such as indium-gallium-zinc-oxide transistors with gate length 45nm and carbon nanotube field effect transistors with gate length 22nm are calibrated to experimental data as in [333-eDRAM](https://ieeexplore.ieee.org/document/11132950)
- **Component Hierarchy**
    - Memory arrays are modeled as a tree of components that each calculate their own dimensions, timing and power
    - The component tree is printed with the results, leaving out components whose values are all zero and merging siblings with the same name (`-u` prints every component and `-f` prints each value on one line under its full path)
- **Custom Memory Cells**
    - Memory cells are defined as C++ classes that read their own parameters and model their own operations
    - New cells can be added with minimal changes to the rest of the program (see [Adding a Custom Cell](#adding-a-custom-cell))
- **YAML Inputs and Outputs**
    - Configuration and cell files are written in YAML, and physical values in cell files are given with units and SI prefixes (e.g., `500 aF`, `10 mV`)
    - Results are also written to `<OutputDirectory><OutputFilePrefix>.yaml`, where `OutputDirectory` defaults to `results/`
- **Bit Cell Configurations**
    - Each configuration references a sample cell calibrated to physical layouts from literature and specifications from industry. For SRAM and eDRAM, the following references were used:
        1. Barth, John, et al. "A 500 MHz random cycle, 1.5 ns latency, SOI embedded DRAM macro featuring a three-transistor micro sense amplifier." IEEE Journal of Solid-State Circuits 43.1 (2008): 86-95.
        2. Barth, John, et al. "A 45 nm SOI embedded DRAM macro for the POWER™ processor 32 MByte on-chip L3 cache." IEEE Journal of Solid-State Circuits 46.1 (2010): 64-75.
        3. Butt, N., et al. "A 0.039 um 2 high performance eDRAM cell based on 32nm High-K/Metal SOI technology." 2010 International Electron Devices Meeting. IEEE, 2010.
        4. Wang, Yih, et al. "Retention time optimization for eDRAM in 22nm tri-gate CMOS technology." 2013 IEEE International Electron Devices Meeting. IEEE, 2013.
        5. Edri, Noa, et al. "Silicon-proven, per-cell retention time distribution model for gain-cell based eDRAMs." IEEE Transactions on Circuits and Systems I: Regular Papers 63.2 (2016): 222-232.
        6. Narinx, Jonathan, et al. "A 24 kb single-well mixed 3T gain-cell eDRAM with body-bias in 28 nm FD-SOI for refresh-free DSP applications." 2019 IEEE Asian Solid-State Circuits Conference (A-SSCC). IEEE, 2019.
        7. Giterman, Robert, et al. "A 1-Mbit fully logic-compatible 3T gain-cell embedded DRAM in 16-nm FinFET." IEEE Solid-State Circuits Letters 3 (2020): 110-113.
        8. Kong, David, et al. "333-eDRAM – 3T Embedded DRAM Leveraging Monolithic 3D Integration of 3 Transistor Types: IGZO, Carbon Nanotube and Silicon FETs." in 2025 62nd ACM/IEEE Design Automation Conference (DAC), IEEE, 2025, pp. 1-7.


## Compilation
**MemSysExplorer** is written in C++23. It can be compiled on both Unix-like OSes and Microsoft Windows. A Makefile is provided for automatic building with the `make` tool.
```
make
```
Running `make` will automatically set the required compiler flags. A separate target `openmp` can be built to enable OpenMP multithreading.
```
make openmp
```
The `openmp` and `debug` targets rebuild everything with their own flags. Run `make clean` before going back to the default build, since `make` alone keeps an existing binary.


## Running Simulations
Example configuration files are provided in the sample_configs folder. Each configuration in sample_configs references a cell in the sample_cells folder. Each sample cell has been calibrated to published physical memory cell layouts/specifications from academia & industry. Run Simulations using the following command:

```
./msxac sample_configs/<chosen_config>.yaml
```
For example, `./msxac sample_configs/sample_srams/samplesram_22nm.yaml`. Running `./msxac -h` lists the options.

## Adding a Custom Cell
Memory cells are defined in `include/cell`. Each cell is a class derived from `mse::cell::MemoryCell` with
- a `Parameters` type derived from `mse::cell::MemoryCellParameters` that reads the cell parameters from the cell file, and a constructor that takes it
- a static `name` that is compared with `Cell Type` in the cell file
- `parameters()` to return the cell's `Parameters`
- `properties()` to describe how the cell is accessed, such as whether it needs refresh or is stacked over the peripherals
- `topology()` to describe the devices connected to each wordline and bitline for capacitance and leakage
- `timing()` and `power()` to give the latency and energy of each cell operation

`Sram6t.hpp` and `Edram3t.hpp` can be used as examples. New cells are added to the program by including the header in `include/cell/types.hpp` and adding the class to `MemoryCellList`. The cell types used by the rest of the program are built from this list at compile time, so a cell file using the new `Cell Type` can be run without any other changes. The legacy cell reader in `src/MemCell.cpp` still checks that every key in the cell file is read, so keys only the new cell uses should be added there too, or each one is warned about as not accessed.

## Example for 333-eDRAM
In addition to the existing configuration parameters in NVSim, MemSysExplorer adds the following parameters for 3T-eDRAMs.

```
MemoryCellInputFile: sample_cells/sample_edram3t_333/sample_eDRAM3T_333eDRAM_cell.yaml

ProcessNode: 7
DeviceRoadmap: LOP

ProcessNodeR: 22
DeviceRoadmapR: CNT

ProcessNodeW: 45
DeviceRoadmapW: IGZO
```

Where `ProcessNode` is the process node of the peripherals, `ProcessNodeR` is the process node of the eDRAM cell read path, and `ProcessNodeW` is the process node of the eDRAM cell write path. In the example above, we are using 7 nm peripherals, CNFETs for the read path and IGZO FETs for the write path. The `MemoryCellInputFile` selects the parameters for the memory cell configuration. For example,
```
Cell Type: eDRAM3T333

Cell Area: 387.76 feat^2
Cell Aspect Ratio: 1.06

Read:
  Mode: voltage

Access:
  Type: CMOS
  Width: 1.64
  Read Width: 3.6

Storage:
  Capacitance: 500 aF
  Max Node Drop: 0.2 V
  Retention Time: 501 us

Min Sense Voltage: 10 mV
```

In NVSim, the feature size is equal to the process node. For example the feature size is 7 nm at the 7 nm node. The feature size for `Cell Area` is equal to the feature size of the peripherals. The read path (`Access.Read Width`) and write path (`Access.Width`) transistor widths are calculated using the feature size of the technology for those transistors. For example, 1.64 $\times$ 45 nm for IGZO and 3.6 $\times$ 22 nm for CNFET. At 14 nm and below the same fields are a **fin count** (a nanosheet-stack count below 3 nm): `Access.Width: 1` and `Access.Read Width: 2` at 7 nm are a one-fin write device and a two-fin read device, and the SRAM widths (`Inverter.Nmos Width`, `Inverter.Pmos Width`, `Access.Width`) and the 1T access device follow the same rule, so 7 nm SRAM and 7 nm eDRAM cells are sized the same way. `Storage.Capacitance` specifies the capacitance of the storage node used in retention time calculations. `Min Sense Voltage` specifies the minimum voltage required for the sense amplifier to detect the correct voltage level. `Storage.Max Node Drop` specifies the maximum voltage drop in storage node voltage before data loss. For 3T eDRAMs, it is desirable to have a small storage node voltage drop to maintain read speed, since the read speed is a function of the storage node voltage. 

When retention time is given using `Storage.Retention Time`, MemSysExplorer uses this value directly. If it is not provided, MemSysExplorer calculates the nominal retention time using C $\times$ $\Delta$ V / Ioff, where C is the storage node capacitance, $\Delta$ V is the maximum storage node drop, and Ioff is the subthreshold leakage of the write path transistor. Process variations can be studied using [msxfi](../msxFI). 

For memories that use monolithic 3D integration (e.g., 333-eDRAM), where the memory cells are fabricated above the silicon peripherals, the decoders and write drivers sit under the cell array and add width or height only where they do not fit within it; the pitch-matched precharger, sense amps and muxes stay next to the cell array.


## Authors

David Kong, Zihan Zhang, Madi Gudin, and Connor Bremner

## Contributing

Contributions are welcome! Please feel free to submit issues, feature requests, or pull requests.

## References

1. Dong, Xiangyu, et al. "Nvsim: A circuit-level performance, energy, and area model for emerging nonvolatile memory." IEEE Transactions on Computer-Aided Design of Integrated Circuits and Systems 31.7 (2012): 994-1007.
2. Poremba, Matt, et al. "Destiny: A tool for modeling emerging 3d nvm and edram caches." 2015 Design, Automation & Test in Europe Conference & Exhibition (DATE). IEEE, 2015.
3. Pentecost, Lillian, et al. "NVMExplorer: A Framework for Cross-Stack Comparisons of Embedded Non-Volatile Memories." 2022 IEEE International Symposium on High-Performance Computer Architecture (HPCA). IEEE, 2022.
4. Lee, Junmo, et al. "Neurosim v1.4: Extending technology support for digital compute-in-memory toward 1nm node." IEEE Transactions on Circuits and Systems I: Regular Papers (2024).
5. Kong, David, et al. "333-eDRAM – 3T Embedded DRAM Leveraging Monolithic 3D Integration of 3 Transistor Types: IGZO, Carbon Nanotube and Silicon FETs." in 2025 62nd ACM/IEEE Design Automation Conference (DAC), IEEE, 2025, pp. 1-7.
6. Waqar, Faaiq, et al. "Optimization and benchmarking of monolithically stackable gain cell memory for last-level cache." IEEE Transactions on Computers (2025).
