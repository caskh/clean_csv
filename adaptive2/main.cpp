#include "third_party/csv-parser/csv.hpp"

#include <algorithm>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string_view>
#include <vector>

std::string_view trim(std::string_view value) {
    constexpr std::string_view whitespace = " \t\r\n";
    const auto first = value.find_first_not_of(whitespace);
    if (first == std::string_view::npos) {
        return {};
    }
    return value.substr(first, value.find_last_not_of(whitespace) - first + 1);
}

int main(int argc, char* argv[]) {
    const bool drop_incomplete = argc == 4 && std::string_view(argv[3]) == "--drop-incomplete";
    if (argc != 3 && !drop_incomplete) {
        std::cerr << "Usage: clean_csv INPUT.csv OUTPUT.csv [--drop-incomplete]\n";
        return 2;
    }

    try {
        if (std::filesystem::exists(argv[2]) && std::filesystem::equivalent(argv[1], argv[2])) {
            throw std::runtime_error("Input and output must be different files");
        }

        csv::CSVFormat format;
        format.delimiter(',').header_row(0).variable_columns(csv::VariableColumnPolicy::KEEP);
        csv::CSVReader reader(argv[1], format);
        const auto& headers = reader.get_col_names();
        if (headers.empty()) {
            throw std::runtime_error("Input CSV has no header");
        }

        std::ofstream output(argv[2], std::ios::binary);
        if (!output) {
            throw std::runtime_error("Could not open the output CSV");
        }

        auto writer = csv::make_csv_writer(output);
        writer.set_auto_flush(false);
        std::vector<std::string_view> fields;
        fields.reserve(headers.size());
        for (const auto& header : headers) {
            fields.push_back(trim(header));
        }
        writer << fields;

        std::size_t written = 0;
        std::size_t skipped = 0;
        for (const auto& row : reader) {
            if (row.size() > headers.size()) {
                throw std::runtime_error("Too many fields in CSV record " + std::to_string(written + skipped + 2));
            }

            fields.clear();
            for (std::size_t i = 0; i < row.size(); ++i) {
                fields.push_back(trim(row[i].get_sv()));
            }
            fields.resize(headers.size());

            const auto missing = std::count_if(fields.begin(), fields.end(), [](std::string_view field) {
                return field.empty();
            });
            if (static_cast<std::size_t>(missing) == fields.size() || (drop_incomplete && missing > 0)) {
                ++skipped;
                continue;
            }
            writer << fields;
            ++written;
        }

        writer.flush();
        output.close();
        if (!output) {
            throw std::runtime_error("Could not finish writing the output CSV");
        }
        std::cerr << "Wrote " << written << " data rows and skipped " << skipped << ".\n";
    } catch (const std::exception& error) {
        std::cerr << "clean_csv: " << error.what() << '\n';
        return 1;
    }
}
