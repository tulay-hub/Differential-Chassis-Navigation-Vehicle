#pragma once

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <unordered_map>
#include <vector>

namespace h7_scan {
struct Point {
  float x, y, z;
};
struct Config {
  double min_height = .28, max_height = .33;
  double range_min = .5, range_max = 20.;
  double angle_min = -3.141592653589793, angle_max = 3.141592653589793;
  double angle_increment = .008726646259971648;
  double support_radius = .08, support_radius_scale = .01, support_radius_max = .22;
  int min_neighbors = 1;
  double cluster_gap = .05, cluster_width = .08, representative_quantile = .5;
  bool enabled = true, center_bins = true;
};
struct Result {
  std::vector<float> raw, filtered;
  size_t height_points = 0, unsupported_points = 0, raw_bins = 0, filtered_bins = 0;
  size_t multiple_depth_bins = 0;
};
struct Cell {
  int x, y;
  bool operator==(const Cell &b) const { return x == b.x && y == b.y; }
};
struct CellHash {
  size_t operator()(const Cell &c) const {
    return (uint64_t(uint32_t(c.x)) << 32) ^ uint32_t(c.y);
  }
};

class Filter {
 public:
  explicit Filter(Config config) : c_(config) {
    if (!std::isfinite(c_.min_height) || !std::isfinite(c_.max_height) ||
        !std::isfinite(c_.range_min) || !std::isfinite(c_.range_max) ||
        !std::isfinite(c_.angle_min) || !std::isfinite(c_.angle_max) ||
        !std::isfinite(c_.angle_increment) || !std::isfinite(c_.support_radius) ||
        !std::isfinite(c_.support_radius_scale) || !std::isfinite(c_.support_radius_max) ||
        !std::isfinite(c_.cluster_gap) || !std::isfinite(c_.cluster_width) ||
        !std::isfinite(c_.representative_quantile) ||
        c_.min_height >= c_.max_height || c_.range_min <= 0 || c_.range_max <= c_.range_min ||
        c_.angle_max <= c_.angle_min || c_.angle_max-c_.angle_min > 6.283186 ||
        c_.angle_increment <= 0 || c_.support_radius <= 0 || c_.support_radius_scale < 0 ||
        c_.support_radius_max < c_.support_radius || c_.min_neighbors < 1 ||
        c_.cluster_gap <= 0 || c_.cluster_width < c_.cluster_gap ||
        c_.representative_quantile < 0 || c_.representative_quantile > .5)
      throw std::invalid_argument("Invalid height, projection or scan filtering parameters");
    // Match the float angular grid used by pointcloud_to_laserscan's LaserScan.
    amin_ = float(c_.angle_min); amax_ = float(c_.angle_max); step_ = float(c_.angle_increment);
    bins_ = size_t(std::ceil((amax_ - amin_) / step_));
    if (bins_ < 2 || bins_ > 100000) throw std::invalid_argument("Invalid scan bin count");
  }
  size_t bins() const { return bins_; }
  float raw_angle_min() const { return amin_; }
  float raw_angle_max() const { return amax_; }
  float increment() const { return step_; }
  float filtered_angle_min() const { return amin_ + (c_.center_bins ? step_*.5f : 0.f); }
  float filtered_angle_max() const { return filtered_angle_min() + float(bins_-1)*step_; }

  Result process(const std::vector<Point> &points) const {
    struct Candidate { float x, y, range; size_t bin; };
    std::vector<Candidate> candidates;
    candidates.reserve(points.size());
    Result result;
    const float inf = std::numeric_limits<float>::infinity();
    result.raw.assign(bins_, inf); result.filtered.assign(bins_, inf);
    for (const auto &p : points) {
      if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) ||
          p.z < c_.min_height || p.z > c_.max_height) continue;
      const double r = std::hypot(double(p.x), double(p.y));
      const double angle = std::atan2(double(p.y), double(p.x));
      if (r < c_.range_min || r > c_.range_max || angle < amin_ || angle > amax_) continue;
      const size_t index = std::min(bins_-1, size_t((angle-amin_)/step_));
      result.raw[index] = std::min(result.raw[index], float(r));
      candidates.push_back({p.x, p.y, float(r), index});
    }
    result.height_points = candidates.size();
    for (float r : result.raw) result.raw_bins += std::isfinite(r);
    if (!c_.enabled) {
      result.filtered = result.raw; result.filtered_bins = result.raw_bins; return result;
    }
    // A bounded spatial hash avoids an all-pairs search. Neighbours are checked
    // in XY so thin height slices do not erase genuine vertical chair legs.
    const double cell_size = c_.support_radius_max;
    std::unordered_map<Cell, std::vector<size_t>, CellHash> cells;
    cells.reserve(candidates.size());
    auto cell_of = [cell_size](float x, float y) {
      return Cell{int(std::floor(x/cell_size)), int(std::floor(y/cell_size))};
    };
    for (size_t i=0; i<candidates.size(); ++i)
      cells[cell_of(candidates[i].x, candidates[i].y)].push_back(i);
    std::vector<std::vector<float>> buckets(bins_);
    for (size_t i=0; i<candidates.size(); ++i) {
      const auto &p=candidates[i]; const auto cell=cell_of(p.x, p.y);
      const double radius=std::min(c_.support_radius_max, c_.support_radius+c_.support_radius_scale*p.range);
      int neighbours=0;
      for (int dx=-1; dx<=1 && neighbours<c_.min_neighbors; ++dx)
        for (int dy=-1; dy<=1 && neighbours<c_.min_neighbors; ++dy) {
          const auto found=cells.find({cell.x+dx, cell.y+dy});
          if (found==cells.end()) continue;
          for (size_t j : found->second) {
            if (i==j) continue;
            const auto &q=candidates[j];
            const double distance2=double(p.x-q.x)*(p.x-q.x)+double(p.y-q.y)*(p.y-q.y);
            if (distance2<=radius*radius && ++neighbours>=c_.min_neighbors) break;
          }
        }
      if (neighbours<c_.min_neighbors) { ++result.unsupported_points; continue; }
      buckets[p.bin].push_back(p.range);
    }
    for (size_t bin=0; bin<bins_; ++bin) {
      auto &ranges=buckets[bin];
      if (ranges.empty()) {
        // A rejected measured return is unknown, not a fabricated clear ray.
        // True unobserved bins retain the baseline converter's infinity value.
        if (std::isfinite(result.raw[bin])) result.filtered[bin]=std::numeric_limits<float>::quiet_NaN();
        continue;
      }
      std::sort(ranges.begin(), ranges.end());
      size_t end=1;
      // Select the closest supported depth group. Never take a median across
      // foreground and background, and prevent single-linkage depth chains.
      while (end<ranges.size() && ranges[end]-ranges[end-1]<=c_.cluster_gap &&
             ranges[end]-ranges[0]<=c_.cluster_width) ++end;
      if (end<ranges.size()) ++result.multiple_depth_bins;
      const size_t representative=size_t(std::floor(c_.representative_quantile*double(end-1)));
      result.filtered[bin]=ranges[representative]; ++result.filtered_bins;
    }
    return result;
  }
 private:
  Config c_;
  float amin_, amax_, step_;
  size_t bins_;
};
}  // namespace h7_scan
